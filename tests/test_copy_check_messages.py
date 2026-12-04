"""Pin the fixed texts of the copy checks.

`first_step.py` writes `str(exc)` of a `CopyCheckRefused` into a log line, so the text of every
refusal has to stay a fixed string with no value from the evidence. The tests read the source
with `ast` and check:

- each `_refuse` call in `copy_checks.py` takes an int literal and a str literal;
- `_refuse` raises one f-string of `number` and `what`;
- each direct construction of `CopyCheckRefused` there takes `UNREADABLE` or a str literal;
- `UNREADABLE`, `_refuse` and `CopyCheckRefused` are each bound once, by a str constant, a `def`
  and a `class`, and are only called, or caught, in that file;
- the other files under `src/dmf_init` only import `CopyCheckRefused` by its name or catch it.

The tests don't follow `getattr` or names held in strings.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "dmf_init"
COPY_CHECKS = SRC / "approval" / "copy_checks.py"
EXCEPTION = "CopyCheckRefused"
NAMED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler,
         ast.MatchAs, ast.MatchStar)


def _module() -> ast.Module:
    return ast.parse(COPY_CHECKS.read_text(encoding="utf-8"))


def _refuse_function(tree: ast.Module) -> ast.FunctionDef:
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_refuse")


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name) and n.func.id == name]


def _is_constant(node: ast.AST, kind: type) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is kind


def _calls_outside_refuse(tree: ast.Module, name: str) -> list[ast.Call]:
    inside = {id(call) for call in _calls(_refuse_function(tree), name)}
    return [call for call in _calls(tree, name) if id(call) not in inside]


def _names_bound(node: ast.AST) -> list[str]:
    """The names a node binds: a store, a def, a class, an argument, an import, a handler."""
    if isinstance(node, ast.Name):
        return [] if isinstance(node.ctx, ast.Load) else [node.id]
    if isinstance(node, NAMED):
        return [node.name or ""]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return node.names
    if isinstance(node, ast.alias):
        return [node.asname or node.name.split(".")[0]]
    return [node.rest or ""] if isinstance(node, ast.MatchMapping) else []


def _bindings(tree: ast.Module, name: str) -> list[ast.AST]:
    return [n for n in ast.walk(tree) if name in _names_bound(n)]


def _caught_types(tree: ast.AST) -> list[ast.AST]:
    """Each type named in an `except` clause, with a tuple spelled out."""
    types = [h.type for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler) and h.type]
    return [t for node in types for t in (node.elts if isinstance(node, ast.Tuple) else [node])]


def _is_one_of(node: ast.AST, allowed: list[ast.AST]) -> bool:
    return any(node is ok for ok in allowed)


def test_every_refuse_call_passes_an_int_literal_and_a_str_literal() -> None:
    for call in _calls(_module(), "_refuse"):
        ok = (len(call.args) == 2 and not call.keywords
              and _is_constant(call.args[0], int) and _is_constant(call.args[1], str))
        assert ok, f"line {call.lineno}: _refuse takes an int literal and a str literal"


def test_direct_raises_use_unreadable_or_a_str_literal() -> None:
    for call in _calls_outside_refuse(_module(), EXCEPTION):
        ok = len(call.args) == 1 and not call.keywords and (
            _is_constant(call.args[0], str)
            or (isinstance(call.args[0], ast.Name) and call.args[0].id == "UNREADABLE"))
        assert ok, f"line {call.lineno}: {EXCEPTION} takes UNREADABLE or a str literal"


def test_refuse_only_raises_one_f_string_of_number_and_what() -> None:
    body = _refuse_function(_module()).body
    assert len(body) == 1 and isinstance(body[0], ast.Raise)
    call = body[0].exc
    assert isinstance(call, ast.Call) and _calls(call, EXCEPTION) == [call]
    assert len(call.args) == 1 and not call.keywords and isinstance(call.args[0], ast.JoinedStr)
    holes = [v.value for v in call.args[0].values if isinstance(v, ast.FormattedValue)]
    assert all(isinstance(h, ast.Name) for h in holes)
    assert {h.id for h in holes} == {"number", "what"}


def test_the_module_holds_at_least_nine_refuse_calls_and_a_direct_raise() -> None:
    tree = _module()
    assert len(_calls(tree, "_refuse")) >= 9
    assert _calls_outside_refuse(tree, EXCEPTION)


def test_the_three_names_are_each_bound_once_by_the_expected_statement() -> None:
    tree = _module()
    unreadable = [n for n in tree.body if isinstance(n, ast.Assign)
                  and [t.id for t in n.targets if isinstance(t, ast.Name)] == ["UNREADABLE"]]
    assert len(unreadable) == 1 and _is_constant(unreadable[0].value, str)
    assert len(_bindings(tree, "UNREADABLE")) == 1
    assert _bindings(tree, "_refuse") == [_refuse_function(tree)]
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == EXCEPTION]
    assert len(classes) == 1 and _bindings(tree, EXCEPTION) == classes


def test_inside_copy_checks_the_names_are_only_called_or_caught() -> None:
    tree = _module()
    calls = [c.func for c in ast.walk(tree) if isinstance(c, ast.Call)]
    uses = {EXCEPTION: calls + _caught_types(tree), "_refuse": calls}
    for name, allowed in uses.items():
        loads = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == name
                 and isinstance(n.ctx, ast.Load)]
        for node in loads:
            assert _is_one_of(node, allowed), f"line {node.lineno}: {name} used loosely"


def test_other_files_only_import_the_exception_by_name_or_catch_it() -> None:
    for path in sorted(SRC.rglob("*.py")):
        if path == COPY_CHECKS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        allowed = _caught_types(tree) + [a for i in ast.walk(tree) if isinstance(i, ast.ImportFrom)
                                         for a in i.names if a.asname is None]
        for node in ast.walk(tree):
            named = (getattr(node, "id", None) or getattr(node, "attr", None)
                     or (node.name.split(".")[-1] if isinstance(node, ast.alias) else None))
            if named == EXCEPTION:
                assert _is_one_of(node, allowed), f"{path.name}: {EXCEPTION} used loosely"
