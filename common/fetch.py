"""HTTP GET напрямую или через порт: тело и заголовки ответа → результат фабрики; файл на диск с SHA-256."""
from __future__ import annotations

import contextlib
import hashlib
from pathlib import Path
from typing import Callable, Iterator

lazy import urllib.parse
lazy import urllib.request
lazy from email.message import Message

from . import loopback


class HttpStatus(OSError):
    """Сервер ответил кодом не 2xx: связь есть, повтор другим путём ответа не изменит."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(f"HTTP {status} {reason}")
        self.status = status


@contextlib.contextmanager
def _get(url: str, headers: dict[str, str] | None, timeout: float, port: int,
         proxy: bool = True) -> Iterator[tuple[Callable[..., bytes], Message]]:
    """(read([n]), заголовки). port 0 — urllib: proxy — с системным прокси Windows, иначе напрямую; port —
    loopback.proxied_get. HttpStatus — код ответа не 2xx, OSError — нет связи."""
    if not port:
        opener = urllib.request.build_opener(*([] if proxy else [urllib.request.ProxyHandler({})]))
        try:
            r = opener.open(urllib.request.Request(url, headers=headers or {}), timeout=timeout)
        except urllib.request.HTTPError as e:
            raise HttpStatus(e.code, e.reason) from e
        with r:
            yield r.read, r.headers
        return
    with loopback.proxied_get(port, url, headers or {}, timeout) as r:
        if r.status >= 300:   # переадресации urllib3 уже прошёл
            raise HttpStatus(r.status, r.reason)
        msg = Message()
        for k, v in r.headers.items():
            msg[k] = v
        yield r.read, msg


def system_proxy(url: str) -> bool:
    """Запрос на url без порта пойдёт через системный прокси (настройки Windows или переменные окружения)."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(parts.hostname or "")


def fetch[T](url: str, parse: Callable[[str, Message], T], headers: dict[str, str] | None = None,
             timeout: float = 20, port: int = 0, proxy: bool = True) -> T:
    """proxy — только для port 0: False — в обход системного прокси."""
    with _get(url, headers, timeout, port, proxy) as (read, msg):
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
