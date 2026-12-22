"""Зависимости между пакетами проекта: каждый импортирует только из разрешённых."""
import ast
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
# Пакеты проекта верхнего уровня: импорт из остального (stdlib, сторонние) не проверяется.
_OWN = {p.parent.name for p in _ROOT.glob("*/__init__.py")}
# Пакет (с подпакетами) → пакеты, из которых он импортирует.
_ALLOWED = {
    "common": {"common"},
    "engine": {"engine", "common"},
    "engine.xray": {"engine.xray", "engine.status", "engine.backoff", "common"},
    "engine.singbox": {"engine.singbox", "engine.status", "engine.backoff", "common"},
    "engine.routing": {"engine.routing", "engine.xray", "engine.singbox", "common"},
    "app": {"app", "engine", "common"},
    "app.state": {"app.state", "engine", "common"},
    "app.services": {"app.services", "app.state", "app.controller", "engine", "common"},
    "app.actions": {"app.actions", "app.services", "app.state", "app.controller", "engine", "common"},
    "gui.kit": {"gui.kit", "common"},
}


def _module(path: Path) -> str:
    return ".".join(path.relative_to(_ROOT).with_suffix("").parts)


def _imported(path: Path) -> set[str]:
    """Модули проекта, из которых импортирует файл; относительные разрешаются от его пакета."""
    package = _module(path).rsplit(".", 1)[0]
    out = set()
    for n in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(n, ast.ImportFrom) and n.level:
            out.add(package.rsplit(".", n.level - 1)[0] + (f".{n.module}" if n.module else ""))
        elif isinstance(n, ast.ImportFrom):
            out.add(n.module)
        elif isinstance(n, ast.Import):
            out.update(a.name for a in n.names)
    return {m for m in out if m.split(".")[0] in _OWN}


def _inside(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


@pytest.mark.parametrize("package", sorted(_ALLOWED))
def test_package_imports(package):
    for path in _ROOT.joinpath(*package.split(".")).rglob("*.py"):
        extra = {m for m in _imported(path) if not any(_inside(m, p) for p in _ALLOWED[package])}
        assert not extra, f"{path.relative_to(_ROOT)} импортирует из {sorted(extra)}"


def test_no_parent_relative_imports():
    """CODESTYLE: «..» в импортах не используется — вне своего пакета импорт абсолютный."""
    bad = [f"{p.relative_to(_ROOT)}:{n.lineno}"
           for p in [*_ROOT.glob("*/**/*.py"), _ROOT / "run.pyw"] if ".venv" not in p.parts
           for n in ast.walk(ast.parse(p.read_text("utf-8"))) if isinstance(n, ast.ImportFrom) and n.level > 1]
    assert not bad, "импорт через «..»: " + ", ".join(bad)


def test_helper_without_gui():
    """Посредник sing-box, сторож и консоль обновления стартуют до импорта GUI: без slint, psutil, app и gui."""
    code = ("import sys, common.winapi, common.runtime.helper, common.runtime.updater, engine.singbox.remote; "
            "import common.texts; "
            "print(' '.join(m for m in sys.modules if m.split('.')[0] in ('slint', 'psutil', 'app', 'gui')))")
    loaded = subprocess.run([sys.executable, "-c", code], cwd=_ROOT, capture_output=True, text=True, check=True)
    assert not loaded.stdout.split()


def test_startup_without_network():
    """Запуск окна без urllib.request, urllib3, http.client и email (~30 мс): у них lazy import (CODESTYLE.md)."""
    code = ("import sys, app.controller, gui.window, gui.tray, engine.singbox.remote; "
            "print(' '.join(m for m in ('urllib.request', 'urllib3', 'http.client', 'email.message', 'email.parser') "
            "if m in sys.modules))")
    loaded = subprocess.run([sys.executable, "-c", code], cwd=_ROOT, capture_output=True, text=True, check=True)
    assert not loaded.stdout.split()
