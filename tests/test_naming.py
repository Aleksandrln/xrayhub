"""Правило «_» из CODESTYLE.md: имя, которое используется только внутри своего модуля, начинается с «_».
Там же — константы модуля сверху, до функций и классов; вспомогательные функции и классы — выше вызывающих.

Использование ищется по имени (Name, атрибут, импорт) в остальных модулях проекта и run.pyw; tests не считаются.
Совпадение имён в разных модулях проверка не различает, поэтому она пропускает часть нарушений, но не даёт
ложных срабатываний.
"""
import ast
import functools
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
# Модули в корне и пакеты (каталоги с __init__.py); tests и .venv не пакеты.
_FILES = (sorted(_ROOT.glob("*.py")) + sorted(f for i in _ROOT.glob("*/__init__.py") for f in i.parent.rglob("*.py"))
          + [_ROOT / "run.pyw"])
_TREES = {f.relative_to(_ROOT).as_posix(): ast.parse(f.read_text("utf-8")) for f in _FILES}
# Переопределённые методы базовых классов: имя задаёт библиотека, вызывает она же (slint.Model).
_OVERRIDES = {"row_count", "row_data"}
_CONST = re.compile(r"_?[A-Z][A-Z0-9_]*$")


@functools.cache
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
        used = _outside(path)
        defs = list(_top_level(tree))
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef) and not cls.name.startswith("_"):
                defs += [(f"{cls.name}.{m}", ln) for m, ln in _members(cls)]
        for name, ln in defs:
            short = name.rsplit(".", 1)[-1]
            if not short.startswith("_") and short not in used and short not in _OVERRIDES:
                bad.add(f"{path}:{ln} {name}")
    assert not bad, "используются только внутри модуля, нужен «_»:\n" + "\n".join(sorted(bad))


def test_private_names_stay_in_module():
    bad = []
    for path, tree in _TREES.items():
        used = _outside(path)
        bad += [f"{path}:{ln} {name}" for name, ln in _top_level(tree)
                if name.startswith("_") and not name.startswith("__") and name in used]
    assert not bad, "используются из других модулей, «_» убрать:\n" + "\n".join(bad)


def test_constants_on_top():
    """Ниже определений — только константа, которую вычисляет функция модуля (xray.config._TEMPLATES)."""
    bad = []
    for path, tree in _TREES.items():
        defs: set[str] = set()
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                defs.add(n.name)
                continue
            names = [t.id for t in _targets(n) if isinstance(t, ast.Name)]
            if defs and names and all(_CONST.match(x) for x in names) and not any(
                    isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in defs
                    for c in ast.walk(n)):
                bad.append(f"{path}:{n.lineno} {', '.join(names)}")
    assert not bad, "константы ниже функций и классов, перенести наверх:\n" + "\n".join(bad)


def _used_in(node: ast.AST) -> set[str]:
    """Имена, на которые ссылается определение, кроме аннотаций и своих локальных переменных."""
    loads, stores = set(), set()

    def walk(n: ast.AST) -> None:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for x in [*n.decorator_list, *n.args.defaults, *filter(None, n.args.kw_defaults), *n.body]:
                walk(x)
        elif isinstance(n, ast.AnnAssign):
            if n.value:
                walk(n.value)
        elif isinstance(n, ast.Name):
            (stores if isinstance(n.ctx, ast.Store) else loads).add(n.id)
        elif not isinstance(n, ast.arg):
            for c in ast.iter_child_nodes(n):
                walk(c)

    walk(node)
    return loads - stores


def test_helpers_above_callers():
    """Функция или класс модуля — выше того, кто на них ссылается; взаимные ссылки не проверяются."""
    bad = []
    for path, tree in _TREES.items():
        defs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        used = {n.name: _used_in(n) - {n.name} for n in defs}
        for i, n in enumerate(defs):
            bad += [f"{path}:{n.lineno} {n.name} → {h.name}" for h in defs[i + 1:]
                    if h.name in used[n.name] and n.name not in used[h.name]]
    assert not bad, "вспомогательные ниже вызывающих, перенести выше:\n" + "\n".join(bad)
