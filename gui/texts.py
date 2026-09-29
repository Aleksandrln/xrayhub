"""Тексты интерфейса из texts.toml: T.раздел.ключ."""
from __future__ import annotations

import tomllib
from pathlib import Path
from types import SimpleNamespace


def _ns(d: dict) -> SimpleNamespace:
    return SimpleNamespace(**{k: _ns(v) if isinstance(v, dict) else v for k, v in d.items()})


T = _ns(tomllib.loads(Path(__file__).with_name("texts.toml").read_text("utf-8")))
