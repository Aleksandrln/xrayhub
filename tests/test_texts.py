"""locales/*.toml ↔ код: каждый T.раздел.ключ есть в эталоне (ru.toml), в нём нет неиспользуемых ключей, у других
языков те же ключи и подстановки {…}. Ключи ищутся в модулях проекта (`T.a.b`) и в разметке Slint (`T.a.b`, `-` в
имени равен `_`)."""
import ast
import re
import string
import tomllib
from pathlib import Path

import pytest

from common import texts

_ROOT = Path(__file__).resolve().parent.parent
_SOURCE = "ru"
_FILES = sorted(f for i in _ROOT.glob("*/__init__.py") for f in i.parent.rglob("*.py")) + [_ROOT / "run.pyw"]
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


def _locale(code: str) -> dict[tuple[str, str], str]:
    data = tomllib.loads((_ROOT / "locales" / f"{code}.toml").read_text("utf-8"))
    return {(section, key): v for section, keys in data.items() if section != "meta" for key, v in keys.items()}


def _fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


def test_used_keys_exist():
    assert not _used() - _locale(_SOURCE).keys()


def test_no_unused_keys():
    assert not _locale(_SOURCE).keys() - _used()


@pytest.mark.parametrize("code", sorted(set(texts.LANGS) - {_SOURCE}))
def test_locale_matches_source(code):
    source, other = _locale(_SOURCE), _locale(code)
    assert source.keys() == other.keys()
    assert [k for k in source if _fields(source[k]) != _fields(other[k])] == []


def test_language_choice(monkeypatch):
    monkeypatch.setattr(texts.winapi, "ui_language", lambda: "")
    for k in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LANG", "ru_RU.UTF-8")
    assert texts.resolve("") == "ru" and texts.resolve("en") == "en"
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert texts.resolve("") == "en" and texts.resolve("xx") == "en"


def test_plural():
    try:
        texts.use("en")
        assert [texts.plural(n, "one", "few", "many") for n in (1, 2, 21)] == ["one", "many", "many"]
        texts.use("ru")
        forms = [texts.plural(n, "one", "few", "many") for n in (1, 2, 5, 21, 12)]
        assert forms == ["one", "few", "many", "one", "many"]
    finally:
        texts.use("ru")
