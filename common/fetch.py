"""HTTP GET: тело и заголовки ответа → результат фабрики."""
from __future__ import annotations

import urllib.request
from email.message import Message
from typing import Callable


def fetch[T](url: str, parse: Callable[[str, Message], T], headers: dict[str, str] | None = None,
             timeout: float = 20) -> T:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return parse(r.read().decode("utf-8", errors="replace"), r.headers)
