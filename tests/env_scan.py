"""Which environment variables a package reads, found in its syntax tree.

`tests/test_config_files.py` holds `.env.example` to this list. A pattern
matched on the text (`getenv("NAME")`) saw only the names written in the call:
`ENV = "ARPENT_REDIS_URL"` followed by `os.getenv(ENV)` went unseen, and so
did every name read through a helper. Here a read is a call of `os.getenv`,
`os.environ.get`, `os.environ[...]` or `... in os.environ`, and its name is
followed to where it is written:

- a string in the call;
- a constant of the module (`ENV = "X"`), or of another one (`redis_store.ENV`);
- each string of a tuple the name loops over (`for var in ("A", "B")`);
- an argument of a function that passes it on (`brd_secrets.get("BRD_TOKEN")`,
  whose `name` reaches `os.getenv`): the function's own calls are then reads;
- a field of a pydantic `BaseSettings` class, read under its name in capitals;
- an f-string, kept as the pattern of the names it can build.

What is left, a name that comes from data (a file, a mapping), is not guessed:
it is listed in `dynamic`, and the test names each of them with its reason.

The copy of the package mutmut tests (scripts/mutate_diff.py) holds every
variant of a mutated function next to it. They are not the project's code and
are not read; the original mutmut keeps aside goes back under its own name.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

NAME = re.compile(r"[A-Z][A-Z0-9_]{2,}")
ANY = "[A-Z0-9_]+"  # what an f-string's hole may hold
# mutmut 3's names: `x_name__mutmut_3`, `xǁClassǁname__mutmut_orig`.
MUTMUT = re.compile(r"x(?:_|ǁ\w+?ǁ)(?P<name>\w+)__mutmut_(?P<which>orig|\d+)")


@dataclass
class Scan:
    names: set[str] = field(default_factory=set)
    #: Regular expressions of the names built at run time (f-strings).
    patterns: set[str] = field(default_factory=set)
    #: (file, function, expression): reads whose name the code does not write.
    dynamic: set[tuple[str, str, str]] = field(default_factory=set)


def _strings(node: ast.AST) -> Optional[list[str]]:
    """The string, or the strings of the tuple/list/set, written at `node`."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        found = [el.value for el in node.elts
                 if isinstance(el, ast.Constant) and isinstance(el.value, str)]
        return found if len(found) == len(node.elts) else None
    # frozenset({"A", "B"}) and the like.
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ("frozenset", "set", "tuple", "list")
            and len(node.args) == 1 and not node.keywords):
        return _strings(node.args[0])
    return None


def _is_environ(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ") or (
        isinstance(node, ast.Name) and node.id == "environ")


def _as_written(tree: ast.Module) -> ast.Module:
    """`tree` without what mutmut added to it: see the module docstring."""
    for holder in ast.walk(tree):
        if not isinstance(holder, (ast.Module, ast.ClassDef)):
            continue
        kept = []
        for node in holder.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if added := MUTMUT.fullmatch(node.name):
                    if added["which"] != "orig":
                        continue
                    node.name = added["name"]
            kept.append(node)
        holder.body = kept
    return tree


class _Module:
    def __init__(self, rel: str, source: str) -> None:
        self.rel = rel
        self.stem = Path(rel).stem
        self.tree = _as_written(ast.parse(source))
        self.constants: dict[str, list[str]] = {}
        #: local name -> module stem (`from . import brd_secrets as vault`)
        self.modules: dict[str, str] = {}
        #: local name -> (module stem, function) (`from .brd_secrets import get as secret`)
        self.functions: dict[str, tuple[str, str]] = {}
        for node in self.tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                self._constant(node.targets[0], node.value)
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                self._constant(node.target, node.value)
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.modules[alias.asname or alias.name.split(".")[0]] = alias.name.split(".")[-1]
            elif isinstance(node, ast.ImportFrom):
                origin = (node.module or "").split(".")[-1]
                for alias in node.names:
                    self.modules[alias.asname or alias.name] = alias.name
                    if origin:
                        self.functions[alias.asname or alias.name] = (origin, alias.name)

    def _constant(self, target: ast.AST, value: ast.AST) -> None:
        found = _strings(value)
        if isinstance(target, ast.Name) and found is not None:
            self.constants[target.id] = found


def scan(sources: dict[str, str]) -> Scan:
    """`sources`: the text of each module by its path relative to the package."""
    modules = [_Module(rel, text) for rel, text in sorted(sources.items())]
    by_stem: dict[str, list[_Module]] = {}
    for m in modules:
        by_stem.setdefault(m.stem, []).append(m)
    # (file, function) -> the position and the name of the parameter it reads.
    readers: dict[tuple[str, str], tuple[int, str]] = {}
    # A helper may be called before the pass that finds it: again until none is new.
    while True:
        known = len(readers)
        out = Scan()
        for m in modules:
            _Visitor(m, by_stem, readers, out).visit(m.tree)
        if len(readers) == known:
            return out


def scan_package(root: Path) -> Scan:
    return scan({p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
                 for p in root.rglob("*.py")})


class _Visitor(ast.NodeVisitor):
    def __init__(self, module: _Module, by_stem: dict[str, list[_Module]],
                 readers: dict[tuple[str, str], tuple[int, str]], out: Scan) -> None:
        self.m = module
        self.by_stem = by_stem
        self.readers = readers
        self.out = out
        self.scopes: list[ast.AST] = []  # the classes and functions around the node
        self.loops: list[dict[str, list[str]]] = []  # loop variables over written strings

    # --- Scopes ------------------------------------------------------------------------------

    def _scoped(self, node: ast.AST) -> None:
        self.scopes.append(node)
        self.generic_visit(node)
        self.scopes.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = _scoped

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        bases = [b.attr if isinstance(b, ast.Attribute) else getattr(b, "id", "") for b in node.bases]
        if "BaseSettings" in bases:
            # pydantic-settings reads each field under its own name, whatever the case.
            self.out.names.update(
                item.target.id.upper() for item in node.body
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
                and item.target.id != "model_config")
        self._scoped(node)

    def _looping(self, node: ast.AST, pairs: list[tuple[ast.AST, ast.AST]]) -> None:
        for target, source in pairs:
            found = self._written(source)
            self.loops.append({target.id: found}
                              if isinstance(target, ast.Name) and found is not None else {})
        self.generic_visit(node)
        del self.loops[len(self.loops) - len(pairs):]

    def visit_For(self, node: ast.For) -> None:
        self._looping(node, [(node.target, node.iter)])

    def _comprehension(self, node: ast.AST) -> None:
        self._looping(node, [(g.target, g.iter) for g in node.generators])  # type: ignore[attr-defined]

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _comprehension

    # --- From an expression to the names it stands for ---------------------------------------

    def _written(self, node: ast.AST) -> Optional[list[str]]:
        found = _strings(node)
        if found is not None:
            return found
        if isinstance(node, ast.Name):
            for loop in reversed(self.loops):
                if node.id in loop:
                    return loop[node.id]
            return self.m.constants.get(node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            stem = self.m.modules.get(node.value.id, node.value.id)
            for other in self.by_stem.get(stem, []):
                if node.attr in other.constants:
                    return other.constants[node.attr]
        return None

    def _function(self) -> Optional[ast.FunctionDef]:
        for scope in reversed(self.scopes):
            if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return scope  # type: ignore[return-value]
        return None

    def _read(self, arg: ast.AST) -> None:
        found = self._written(arg)
        if found is not None:
            self.out.names.update(n for n in found if NAME.fullmatch(n))
            return
        if isinstance(arg, ast.JoinedStr):
            self.out.patterns.add("".join(
                re.escape(str(part.value)) if isinstance(part, ast.Constant) else ANY
                for part in arg.values))
            return
        fn = self._function()
        if fn is not None and isinstance(arg, ast.Name) and not any(arg.id in loop for loop in self.loops):
            params = [a.arg for a in fn.args.posonlyargs + fn.args.args]
            # A method is called without its `self`.
            if self.scopes.index(fn) > 0 and isinstance(self.scopes[self.scopes.index(fn) - 1], ast.ClassDef):
                params = params[1:]
            if arg.id in params:
                self.readers[(self.m.rel, fn.name)] = (params.index(arg.id), arg.id)
                return
        where = ".".join(getattr(s, "name", "?") for s in self.scopes) or "<module>"
        self.out.dynamic.add((self.m.rel, where, ast.unparse(arg)))

    # --- Reads -------------------------------------------------------------------------------

    def _reader_called(self, func: ast.AST) -> Optional[tuple[int, str]]:
        """The parameter that names a variable, when `func` is a helper that reads one."""
        if isinstance(func, ast.Name):
            stem, name = self.m.functions.get(func.id, (self.m.stem, func.id))
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            owner = func.value.id
            stem = self.m.stem if owner in ("self", "cls") else self.m.modules.get(owner, owner)
            name = func.attr
        else:
            return None
        for other in self.by_stem.get(stem, []):
            if (other.rel, name) in self.readers:
                return self.readers[(other.rel, name)]
        return None

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        direct = (isinstance(func, ast.Attribute) and func.attr == "getenv") or (
            isinstance(func, ast.Name) and func.id == "getenv") or (
            isinstance(func, ast.Attribute) and func.attr == "get" and _is_environ(func.value))
        if direct and node.args:
            self._read(node.args[0])
        elif (reader := self._reader_called(func)) is not None:
            index, param = reader
            given = node.args[index] if index < len(node.args) else next(
                (k.value for k in node.keywords if k.arg == param), None)
            if given is not None:
                self._read(given)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if _is_environ(node.value) and isinstance(node.ctx, ast.Load):
            self._read(node.slice)
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        if (len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn))
                and _is_environ(node.comparators[0])):
            self._read(node.left)
        self.generic_visit(node)
