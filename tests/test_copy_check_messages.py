"""Pin the fixed texts of the copy checks.

`first_step.py` writes `str(exc)` of a `CopyCheckRefused` into a log line, so the text of every
refusal has to stay a fixed string with no value from the evidence. The tests read the source
of `copy_checks.py` with `ast` and check that each refusal is built only from literals.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "dmf_init"
COPY_CHECKS = SRC / "approval" / "copy_checks.py"
EXCEPTION = "CopyCheckRefused"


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


def test_every_refuse_call_passes_an_int_literal_and_a_str_literal() -> None:
    for call in _calls(_module(), "_refuse"):
        ok = (len(call.args) == 2 and not call.keywords
              and _is_constant(call.args[0], int) and _is_constant(call.args[1], str))
        assert ok, f"line {call.lineno}: _refuse takes an int literal and a str literal"


def test_direct_raises_use_unreadable_or_a_str_literal() -> None:
    tree = _module()
    for call in _calls_outside_refuse(tree, EXCEPTION):
        ok = len(call.args) == 1 and not call.keywords and (
            _is_constant(call.args[0], str)
            or (isinstance(call.args[0], ast.Name) and call.args[0].id == "UNREADABLE"))
        assert ok, f"line {call.lineno}: {EXCEPTION} takes UNREADABLE or a str literal"
    assigned = [n for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "UNREADABLE" for t in n.targets)]
    assert len(assigned) == 1 and _is_constant(assigned[0].value, str)


def test_refuse_only_raises_one_f_string_of_number_and_what() -> None:
    body = _refuse_function(_module()).body
    assert len(body) == 1 and isinstance(body[0], ast.Raise)
    call = body[0].exc
    assert isinstance(call, ast.Call) and _calls(call, EXCEPTION) == [call]
    assert len(call.args) == 1 and not call.keywords and isinstance(call.args[0], ast.JoinedStr)
    holes = [v.value for v in call.args[0].values if isinstance(v, ast.FormattedValue)]
    assert all(isinstance(h, ast.Name) for h in holes)
    assert {h.id for h in holes} == {"number", "what"}


def test_the_module_still_holds_nine_refusals_and_one_direct_raise() -> None:
    tree = _module()
    assert len(_calls(tree, "_refuse")) >= 9
    assert _calls_outside_refuse(tree, EXCEPTION)


def test_no_other_source_file_builds_or_subclasses_the_exception() -> None:
    for path in sorted(SRC.rglob("*.py")):
        if path == COPY_CHECKS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
                 and EXCEPTION in {getattr(c.func, "id", None), getattr(c.func, "attr", None)}]
        bases = [b for c in ast.walk(tree) if isinstance(c, ast.ClassDef) for b in c.bases
                 if EXCEPTION in {getattr(b, "id", None), getattr(b, "attr", None)}]
        assert not calls and not bases, f"{path.name} builds or subclasses {EXCEPTION}"
