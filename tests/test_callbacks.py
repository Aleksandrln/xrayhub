"""Обработчики виджетов в gui/ — функции и методы `on_*` / `_on_*`; lambda только передаёт им аргументы
или шлёт виртуальное событие Tk (`event_generate`). "" в bind — снятие привязки.

Проверяются `command=`, колбэки bind, bind_all, bind_class, after, protocol и пункты popup, toolbar.
gui/kit не проверяется: его хелперы передают колбэки дальше.
"""
import ast
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_HANDLER = re.compile(r"_?on_\w+")
# функция или метод → индекс колбэка среди позиционных аргументов
_POSITIONS = {"bind": 1, "bind_all": 1, "bind_class": 2, "after": 1, "protocol": 1}


def _name(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _is_handler(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant) and node.value == "":
        return True
    if isinstance(node, ast.Lambda):
        node = node.body.func if isinstance(node.body, ast.Call) else node.body
    name = _name(node)
    return bool(_HANDLER.fullmatch(name)) or name == "event_generate"


def _items(node: ast.expr):
    """Пункты `(текст, команда)`; `cond and (…)` — последний операнд, `*[… for …]` — элемент генератора."""
    if isinstance(node, ast.Starred):
        node = node.value
    if isinstance(node, ast.ListComp):
        node = node.elt
    if isinstance(node, ast.BoolOp):
        node = node.values[-1]
    if isinstance(node, ast.Tuple) and len(node.elts) > 1:
        yield node.elts[1]


def _callbacks(tree: ast.AST):
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        name = _name(n.func)
        yield from (k.value for k in n.keywords if k.arg == "command")
        if (i := _POSITIONS.get(name)) is not None and len(n.args) > i:
            yield n.args[i]
        elif name == "toolbar":
            for a in n.args[1:]:
                yield from _items(a)
        elif name == "popup" and len(n.args) > 1 and isinstance(n.args[1], (ast.List, ast.ListComp)):
            elts = n.args[1].elts if isinstance(n.args[1], ast.List) else [n.args[1]]
            for e in elts:
                yield from _items(e)


def test_callbacks_are_on_handlers():
    bad = []
    for f in sorted((_ROOT / "gui").rglob("*.py")):
        if f.parent.name == "kit":
            continue
        for cb in _callbacks(ast.parse(f.read_text("utf-8"))):
            if not _is_handler(cb):
                bad.append(f"{f.relative_to(_ROOT).as_posix()}:{cb.lineno} {ast.unparse(cb)}")
    assert not bad, "колбэк не через on_*:\n" + "\n".join(bad)
