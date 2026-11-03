"""Тексты интерфейса и сообщений из locales/<код>.toml: в Python — T.раздел.ключ, в разметке Slint — глобал T
(gui/kit/ui.py). Язык меняет use, на ходу: строки читаются из T при каждом обращении."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from types import SimpleNamespace

from . import winapi

_LOCALES = Path(__file__).resolve().parent.parent / "locales"
_FALLBACK = "en"  # язык ОС, которого нет в locales/
_META = "meta"  # раздел файла о самом языке (name — название на этом языке), не тексты

T = SimpleNamespace()
_lang = ""


def _read_locale(code: str) -> dict:
    return tomllib.loads((_LOCALES / f"{code}.toml").read_text("utf-8"))


def _ns(d: dict) -> SimpleNamespace:
    return SimpleNamespace(**{k: _ns(v) if isinstance(v, dict) else v for k, v in d.items()})


def _languages() -> dict[str, str]:
    return {p.stem: _read_locale(p.stem)[_META]["name"] for p in sorted(_LOCALES.glob("*.toml"))}


LANGS = _languages()  # код → название на этом языке


def _system_lang() -> str:
    """Код языка ОС: 'ru' из 'ru-RU' (Windows) или 'ru_RU.UTF-8' (LC_ALL, LC_MESSAGES, LANG)."""
    name = winapi.ui_language() or next(
        (v for k in ("LC_ALL", "LC_MESSAGES", "LANG") if (v := os.environ.get(k))), "")
    return name.replace("-", "_").split("_")[0].split(".")[0].lower()


def resolve(lang: str) -> str:
    """Код языка для настройки lang: '' — язык ОС; нет в LANGS — _FALLBACK."""
    code = lang or _system_lang()
    return code if code in LANGS else _FALLBACK


def use(lang: str) -> None:
    """Тексты T — языка resolve(lang). Разделы заменяются по одному, без очистки: фоновый поток, читающий T
    в это время, получит раздел старого или нового языка (ключи у языков одни, tests/test_texts.py)."""
    global _lang
    _lang = resolve(lang)
    data = _read_locale(_lang)
    data.pop(_META)
    vars(T).update(vars(_ns(data)))


def current() -> str:
    """Код языка текстов T."""
    return _lang


use("")


def plural(n: int, one: str, few: str, many: str) -> str:
    """Форма слова при числе n. ru: one — 1, 21; few — 2–4, 22–24; many — остальные. Другие языки: one — 1,
    иначе many (few у них совпадает с many)."""
    if _lang != "ru":
        return one if n == 1 else many
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many
