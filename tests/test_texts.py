"""gui/kit/texts.toml ↔ код: каждый T.раздел.ключ есть в файле, в файле нет неиспользуемых ключей.
Ключи ищутся в Python (`T.a.b`) и в разметке Slint (`T.a.b`, `-` в имени равен `_`)."""
import ast
import re
import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_FILES = sorted((_ROOT / "gui").rglob("*.py")) + [_ROOT / "run.pyw"]
_SLINT = sorted((_ROOT / "gui").rglob("*.slint"))
_SLINT_KEY = re.compile(r"\bT\.([\w-]+)\.([\w-]+)")


def _used() -> set[tuple[str, str]]:
    out = set()
    for f in _FILES:
        for n in ast.walk(ast.parse(f.read_text("utf-8"))):
            if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Attribute)
                    and isinstance(n.value.value, ast.Name) and n.value.value.id == "T"):
                out.add((n.value.attr, n.attr))
    for f in _SLINT:
        out.update((a.replace("-", "_"), b.replace("-", "_")) for a, b in _SLINT_KEY.findall(f.read_text("utf-8")))
    return out


def _defined() -> set[tuple[str, str]]:
    data = tomllib.loads((_ROOT / "gui" / "kit" / "texts.toml").read_text("utf-8"))
    return {(section, key) for section, keys in data.items() for key in keys}


def test_used_keys_exist():
    assert not _used() - _defined()


def test_no_unused_keys():
    assert not _defined() - _used()
