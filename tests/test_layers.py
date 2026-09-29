"""Зависимости между пакетами проекта: каждый импортирует только из разрешённых."""
import ast
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
# Модули и пакеты проекта верхнего уровня: импорт из остального (stdlib, сторонние) не проверяется.
_OWN = {p.stem for p in _ROOT.glob("*.py")} | {p.parent.name for p in _ROOT.glob("*/__init__.py")}
_ALLOWED = {
    "common": {"common"},
    "servers": {"servers"},
    "engine": {"engine", "common", "servers"},
}


def _imported_packages(path: Path, package: str) -> set[str]:
    """Модули и пакеты проекта верхнего уровня, из которых импортирует модуль (относительные — это свой пакет)."""
    out = set()
    for n in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(n, ast.ImportFrom) and n.level:
            out.add(package)
        elif isinstance(n, ast.ImportFrom):
            out.add(n.module.split(".")[0])
        elif isinstance(n, ast.Import):
            out.update(a.name.split(".")[0] for a in n.names)
    return out & _OWN


@pytest.mark.parametrize("package", sorted(_ALLOWED))
def test_package_imports(package):
    for path in (_ROOT / package).rglob("*.py"):
        extra = _imported_packages(path, package) - _ALLOWED[package]
        assert not extra, f"{path.relative_to(_ROOT)} импортирует из {sorted(extra)}"
