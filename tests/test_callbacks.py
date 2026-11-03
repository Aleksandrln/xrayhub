"""Обработчики событий в gui/ — функции и методы `on_*` / `_on_*`; lambda только передаёт им аргументы.

Проверяются колбэки Slint (`bind(цель, имя=обработчик)`), таймеры (`Timer.start`, `Timer.single_shot`), пункты
меню (`menu`), выбор файла (`pick_file`, `pick_exe`), подтверждение (`confirm`) и колбэки диалогов (`dialogs.*`).
"""
import ast
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_HANDLER = re.compile(r"_?on_\w+")
# функция или метод → индекс колбэка среди позиционных аргументов
_POSITIONS = {"start": 2, "single_shot": 1, "pick_file": 2, "pick_exe": 1, "confirm": 2}
# методы MainWindow.dialogs → индексы колбэков
_DIALOGS = {"subscription": (0,), "rename": (1,), "pin_server": (1,), "auto_server": (1,), "merge": (2,),
            "rule": (0,), "target": (1, 2, 3), "pick_app": (0,), "backup": (1,)}


def _name(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _is_handler(node: ast.expr) -> bool:
    if isinstance(node, ast.Lambda):
        node = node.body.func if isinstance(node.body, ast.Call) else node.body
    return bool(_HANDLER.fullmatch(_name(node)))


def _action(node: ast.expr) -> ast.expr | None:
    """Действие пункта: второй элемент `(текст, действие[, отмечен])` или аргумент `Item(текст, действие, …)`."""
    if isinstance(node, ast.Tuple) and len(node.elts) > 1:
        return node.elts[1]
    if isinstance(node, ast.Call) and _name(node.func) == "Item":
        return node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "action"),
                                                             None)
    return None


def _items(node: ast.expr):
    """Действия пунктов из списка menu; `cond and (…)` — последний операнд; действие-список — вложенное меню."""
    if isinstance(node, ast.BoolOp):
        node = node.values[-1]
    if (sub := _action(node)) is not None:
        if isinstance(sub, ast.List):
            for e in sub.elts:
                yield from _items(e)
        elif isinstance(sub, ast.ListComp):
            yield from _items(sub.elt)
        elif not isinstance(sub, (ast.Call, ast.Name)) or _name(sub).startswith(("_on_", "on_")):
            yield sub  # список пунктов из функции или переменной проверяется там, где он собран


def _callbacks(tree: ast.AST):
    for n in ast.walk(tree):
        if (isinstance(n, ast.ListComp) and isinstance(_action(n.elt), (ast.Lambda, ast.List, ast.ListComp))):
            yield from _items(n.elt)  # пункты меню, собранные генератором
        if not isinstance(n, ast.Call):
            continue
        name = _name(n.func)
        if name == "bind":
            yield from (kw.value for kw in n.keywords)
        elif (i := _POSITIONS.get(name)) is not None and len(n.args) > i:
            yield n.args[i]
        elif name in _DIALOGS and isinstance(n.func, ast.Attribute) and _name(n.func.value) == "dialogs":
            yield from (n.args[i] for i in _DIALOGS[name] if i < len(n.args))
        elif name == "menu" and n.args and isinstance(n.args[0], ast.List):
            for e in n.args[0].elts:
                yield from _items(e)


def test_callbacks_are_on_handlers():
    bad = []
    for f in sorted((_ROOT / "gui").rglob("*.py")):
        for cb in _callbacks(ast.parse(f.read_text("utf-8"))):
            if not _is_handler(cb):
                bad.append(f"{f.relative_to(_ROOT).as_posix()}:{cb.lineno} {ast.unparse(cb)}")
    assert not bad, "колбэк не через on_*:\n" + "\n".join(bad)


def test_checks_something():
    """Проверка не пустая: шаблоны находят колбэки в коде."""
    found = sum(1 for f in (_ROOT / "gui").rglob("*.py") for _ in _callbacks(ast.parse(f.read_text("utf-8"))))
    assert found > 100
