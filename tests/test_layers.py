"""Зависимости между пакетами xrayhub: каждый импортирует только из разрешённых."""
import ast
from pathlib import Path

import pytest

_PKG = Path(__file__).resolve().parent.parent / "xrayhub"
_ALLOWED = {
    "common": {"common"},
    "servers": {"servers"},
    "engine": {"engine", "common", "servers"},
}


def _imported_packages(path: Path, package: str) -> set[str]:
    """Пакеты xrayhub первого уровня, из которых импортирует модуль (относительные — это свой пакет)."""
    out = set()
    for n in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(n, ast.ImportFrom) and n.level:
            out.add(package)
        elif isinstance(n, ast.ImportFrom) and (n.module or "").startswith("xrayhub"):
            parts = n.module.split(".")
            out.update([parts[1]] if len(parts) > 1 else [a.name for a in n.names])
        elif isinstance(n, ast.Import):
            out.update(a.name.split(".")[1] for a in n.names if a.name.startswith("xrayhub."))
    return out


@pytest.mark.parametrize("package", sorted(_ALLOWED))
def test_package_imports(package):
    for path in (_PKG / package).rglob("*.py"):
        extra = _imported_packages(path, package) - _ALLOWED[package]
        assert not extra, f"{path.relative_to(_PKG)} импортирует из {sorted(extra)}"
