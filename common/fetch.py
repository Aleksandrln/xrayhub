"""HTTP GET: тело и заголовки ответа → результат фабрики; файл на диск с SHA-256."""
from __future__ import annotations

import hashlib
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Callable


def fetch[T](url: str, parse: Callable[[str, Message], T], headers: dict[str, str] | None = None,
             timeout: float = 20) -> T:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return parse(r.read().decode("utf-8", errors="replace"), r.headers)


def download(url: str, path: Path, on_progress: Callable[[int, int], None], headers: dict[str, str] | None = None,
             timeout: float = 30) -> str:
    """Файл → path, on_progress(получено, всего; 0 — размер неизвестен) после каждого блока; SHA-256 файла (hex)."""
    req = urllib.request.Request(url, headers=headers or {})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=timeout) as r, path.open("wb") as f:
        total, done = int(r.headers.get("Content-Length") or 0), 0
        while chunk := r.read(1 << 16):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            on_progress(done, total)
    return h.hexdigest()
