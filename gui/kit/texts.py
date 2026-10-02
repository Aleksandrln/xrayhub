"""Тексты интерфейса из texts.toml: в Python — T.раздел.ключ, в разметке Slint — глобал T (slint_source)."""
from __future__ import annotations

import tomllib
from pathlib import Path
from types import SimpleNamespace

_DATA = tomllib.loads(Path(__file__).with_name("texts.toml").read_text("utf-8"))


def _ns(d: dict) -> SimpleNamespace:
    return SimpleNamespace(**{k: _ns(v) if isinstance(v, dict) else v for k, v in d.items()})


T = _ns(_DATA)


def _literal(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def slint_source() -> str:
    """Модуль Slint с глобалом T: раздел — структура, ключ — её поле (`T.subs.add_sub` в разметке)."""
    out = []
    for section, keys in _DATA.items():
        fields = ", ".join(f"{k}: string" for k in keys)
        out.append(f"struct Texts_{section} {{ {fields} }}")
    out.append("export global T {")
    for section, keys in _DATA.items():
        values = ", ".join(f"{k}: {_literal(v)}" for k, v in keys.items())
        out.append(f"    out property <Texts_{section}> {section}: {{ {values} }};")
    out.append("}")
    return "\n".join(out) + "\n"
