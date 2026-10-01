"""Правило «_» из CODESTYLE.md: имя, которое используется только внутри своего модуля, начинается с «_».

Использование ищется по имени (Name, атрибут, импорт) в остальных модулях проекта и run.pyw; tests не считаются.
Совпадение имён в разных модулях проверка не различает, поэтому она пропускает часть нарушений, но не даёт
ложных срабатываний.
"""
import ast
from pathlib import Path

from gui.kit.elements import Event, State
from gui.layout import events, states

_ROOT = Path(__file__).resolve().parent.parent
# Модули в корне и пакеты (каталоги с __init__.py); tests и .venv не пакеты.
_FILES = (sorted(_ROOT.glob("*.py")) + sorted(f for i in _ROOT.glob("*/__init__.py") for f in i.parent.rglob("*.py"))
          + [_ROOT / "run.pyw"])
_TREES = {f.relative_to(_ROOT).as_posix(): ast.parse(f.read_text("utf-8")) for f in _FILES}
# Переопределённые методы базовых классов: имя задаёт библиотека, вызывает она же.
_OVERRIDES = {"report_callback_exception"}
# Макеты: код проекта их не вызывает, имена в них не проверяются, ссылки из них учитываются.
_LAYOUTS = "gui/layout/"
# Обработчики событий и состояний макета у подписчиков (`on_port_remove`): имя строит elements, в коде его нет.
_SUBSCRIBERS = {v._method for m in (events, states) for c in vars(m).values() if isinstance(c, type)
                for v in vars(c).values() if isinstance(v, (Event, State))}


def _refs(tree: ast.AST) -> set[str]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Attribute):
            out.add(n.attr)
        elif isinstance(n, ast.alias):
            out.add(n.name.rsplit(".", 1)[-1])
    return out


def _is_dataclass(cls: ast.ClassDef) -> bool:
    return any(isinstance(d, ast.Name) and d.id == "dataclass"
               or isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "dataclass"
               for d in cls.decorator_list)


def _targets(node: ast.stmt) -> list[ast.expr]:
    if isinstance(node, ast.Assign):
        return node.targets
    if isinstance(node, ast.AnnAssign):
        return [node.target]
    return []


def _top_level(tree: ast.Module):
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            yield n.name, n.lineno
        for t in _targets(n):
            if isinstance(t, ast.Name):
                yield t.id, n.lineno


def _members(cls: ast.ClassDef):
    """Методы, атрибуты класса и self.x. Поля dataclass — данные (сериализация, конструктор), не проверяются."""
    for n in cls.body:
        if isinstance(n, ast.FunctionDef):
            yield n.name, n.lineno
        elif isinstance(n, ast.Assign) or isinstance(n, ast.AnnAssign) and not _is_dataclass(cls):
            for t in _targets(n):
                if isinstance(t, ast.Name):
                    yield t.id, n.lineno
    for n in ast.walk(cls):
        for t in _targets(n):
            for a in ast.walk(t):
                if isinstance(a, ast.Attribute) and isinstance(a.value, ast.Name) and a.value.id == "self":
                    yield a.attr, n.lineno


def _outside(path: str) -> set[str]:
    return set().union(*(_refs(t) for p, t in _TREES.items() if p != path))


def test_module_only_names_are_private():
    bad = set()
    for path, tree in _TREES.items():
        if path.startswith(_LAYOUTS):
            continue
        used = _outside(path) | _OVERRIDES | _SUBSCRIBERS
        defs = list(_top_level(tree))
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef) and not cls.name.startswith("_"):
                defs += [(f"{cls.name}.{m}", ln) for m, ln in _members(cls)]
        for name, ln in defs:
            short = name.rsplit(".", 1)[-1]
            if not short.startswith("_") and short not in used:
                bad.add(f"{path}:{ln} {name}")
    assert not bad, "используются только внутри модуля, нужен «_»:\n" + "\n".join(sorted(bad))


def test_private_names_stay_in_module():
    bad = []
    for path, tree in _TREES.items():
        used = _outside(path)
        bad += [f"{path}:{ln} {name}" for name, ln in _top_level(tree)
                if name.startswith("_") and not name.startswith("__") and name in used]
    assert not bad, "используются из других модулей, «_» убрать:\n" + "\n".join(bad)
