"""HTTP GET: тело ответа → результат фабрики."""
from __future__ import annotations

import urllib.request
from typing import Callable, TypeVar

_T = TypeVar("_T")


def fetch(url: str, parse: Callable[[str], _T], headers: dict[str, str] | None = None, timeout: float = 20) -> _T:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return parse(r.read().decode("utf-8", errors="replace"))
