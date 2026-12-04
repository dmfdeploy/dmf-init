"""Pin a convention of the copy check texts.

`first_step.py` writes `str(exc)` of a `CopyCheckRefused` into a log line. The tests read
`copy_checks.py` with `ast` and check one convention: every `CopyCheckRefused` there is built as the
direct operand of a `raise`, from fixed text. That text is a `_refuse` call with literals, or
`UNREADABLE`, or a str literal. The other files under `src/dmf_init` only import the exception by
name or catch it.

The tests guard against an honest mistake, and don't defend against deliberate evasion. They don't
cover lookups by string or reflection (`getattr`, `globals()`, `__dict__`), changes at run time from
other modules, a generic `except` that catches the raised exception and changes it, subclasses
defined elsewhere, changes to the catch and log path in `first_step.py`, or code outside
`src/dmf_init`.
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


def test_refuse_raises_the_fixed_f_string() -> None:
    expected = ast.parse(
        'raise CopyCheckRefused(f"check {number} of the first credential failed: {what}")').body[0]
    body = _refuse_function(_module()).body
    assert len(body) == 1 and ast.dump(body[0]) == ast.dump(expected)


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


def _parents(tree: ast.Module) -> dict[int, ast.AST]:
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _loads(tree: ast.Module, name: str) -> list[ast.Name]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == name
            and isinstance(n.ctx, ast.Load)]


def _is_raised_exception_call(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    """A `CopyCheckRefused(...)` call that is the `exc` of a `raise` with no cause but `None`."""
    raised = parents.get(id(node))
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == EXCEPTION and isinstance(raised, ast.Raise)
            and raised.exc is node and (raised.cause is None or _is_none(raised.cause)))


def _is_none(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def test_every_copy_check_refused_is_the_operand_of_a_raise_with_no_cause() -> None:
    tree = _module()
    parents = _parents(tree)
    for node in _loads(tree, EXCEPTION):
        call = parents[id(node)]
        assert _is_raised_exception_call(call, parents) and call.func is node, (
            f"line {node.lineno}: {EXCEPTION} is built outside a plain raise")
    assert not [t for t in _caught_types(tree) if isinstance(t, ast.Name) and t.id == EXCEPTION]


def test_refuse_is_only_called() -> None:
    tree = _module()
    parents = _parents(tree)
    for node in _loads(tree, "_refuse"):
        call = parents[id(node)]
        assert isinstance(call, ast.Call) and call.func is node, f"line {node.lineno}: not a call"


def test_unreadable_is_only_the_argument_of_a_raised_copy_check_refused() -> None:
    tree = _module()
    parents = _parents(tree)
    for node in _loads(tree, "UNREADABLE"):
        call = parents[id(node)]
        assert _is_raised_exception_call(call, parents) and call.args == [node], (
            f"line {node.lineno}: UNREADABLE is used outside a raised {EXCEPTION}")


def test_the_exception_class_is_a_bare_value_error_with_only_a_docstring() -> None:
    cls = next(n for n in _module().body if isinstance(n, ast.ClassDef) and n.name == EXCEPTION)
    assert [ast.dump(b) for b in cls.bases] == [ast.dump(ast.Name("ValueError", ast.Load()))]
    assert not cls.decorator_list and not cls.keywords
    assert len(cls.body) == 1 and isinstance(cls.body[0], ast.Expr)
    assert _is_constant(cls.body[0].value, str)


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
