"""HTTP GET напрямую или через порт: тело и заголовки ответа → результат фабрики; файл на диск с SHA-256.
Сетевые модули импортируются внутри функций (CODESTYLE.md)."""
from __future__ import annotations

import contextlib
import hashlib
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterator

from . import loopback

if TYPE_CHECKING:
    from email.message import Message


@contextlib.contextmanager
def _get(url: str, headers: dict[str, str] | None, timeout: float,
         port: int) -> Iterator[tuple[Callable[..., bytes], Message]]:
    """(read([n]), заголовки). port 0 — urllib (системный прокси Windows), иначе — loopback.proxied_get."""
    if not port:
        import urllib.request
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as r:
            yield r.read, r.headers
        return
    from email.message import Message
    with loopback.proxied_get(port, url, headers or {}, timeout) as r:
        msg = Message()
        for k, v in r.headers.items():
            msg[k] = v
        yield r.read, msg


def fetch[T](url: str, parse: Callable[[str, Message], T], headers: dict[str, str] | None = None,
             timeout: float = 20, port: int = 0) -> T:
    with _get(url, headers, timeout, port) as (read, msg):
        return parse(read().decode("utf-8", errors="replace"), msg)


def download(url: str, path: Path, on_progress: Callable[[int, int], None], headers: dict[str, str] | None = None,
             timeout: float = 30, port: int = 0) -> str:
    """Файл → path, on_progress(получено, всего; 0 — размер неизвестен) после каждого блока; SHA-256 файла (hex)."""
    h = hashlib.sha256()
    with _get(url, headers, timeout, port) as (read, msg), path.open("wb") as f:
        total, done = int(msg.get("Content-Length") or 0), 0
        while chunk := read(1 << 16):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            on_progress(done, total)
    return h.hexdigest()
