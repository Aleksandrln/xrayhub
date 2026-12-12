"""HTTP GET через системный прокси, напрямую или через порт: тело и заголовки ответа → результат фабрики; файл на диск
с SHA-256; any_way — те же запросы с переходом на следующий путь."""
from __future__ import annotations

import contextlib
import hashlib
from pathlib import Path
from typing import Callable, Iterator

lazy import urllib.parse
lazy import urllib.request
lazy from email.message import Message

from . import loopback
from .texts import T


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


def _system_proxy(url: str) -> bool:
    """Запрос на url без порта пойдёт через системный прокси (настройки Windows или переменные окружения)."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(parts.hostname or "")


def fetch[T](url: str, parse: Callable[[str, Message], T], headers: dict[str, str] | None = None,
             timeout: float = 20, port: int = 0, proxy: bool = True) -> T:
    """proxy — только для port 0: False — в обход системного прокси."""
    with _get(url, headers, timeout, port, proxy) as (read, msg):
        return parse(read().decode("utf-8", errors="replace"), msg)


def download(url: str, path: Path, on_progress: Callable[[int, int], None], headers: dict[str, str] | None = None,
             timeout: float = 30, port: int = 0, proxy: bool = True) -> str:
    """Файл → path, on_progress(получено, всего; 0 — размер неизвестен) после каждого блока; SHA-256 файла (hex)."""
    h = hashlib.sha256()
    with _get(url, headers, timeout, port, proxy) as (read, msg), path.open("wb") as f:
        total, done = int(msg.get("Content-Length") or 0), 0
        while chunk := read(1 << 16):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            on_progress(done, total)
    return h.hexdigest()


def any_way[R](call: Callable[..., R], url: str, *args, port: int = 0,
               on_fallback: Callable[[str, str], None] | None = None) -> R:
    """call(url, *args) (fetch или download) путями по очереди: системный прокси (если задан для url), напрямую,
    порт работающей группы (port; 0 — нет). Нет связи (OSError) — следующий путь; ответ с кодом (HttpStatus)
    и ValueError (недопустимый URL) — без повтора: другим путём будет то же. Удалось не с первого пути —
    on_fallback(путь, ошибки прежних). При работающем TUN «напрямую» — по правилам, как у любого приложения."""
    ways: list[tuple[str, dict]] = [(T.fetch.via_proxy, {}), (T.fetch.via_direct, {"proxy": False})] \
        if _system_proxy(url) else [(T.fetch.via_direct, {})]
    if port:
        ways.append((T.fetch.via_port.format(port=port), {"port": port}))
    errors = []
    for way, kw in ways:
        try:
            result = call(url, *args, **kw)
        except HttpStatus:
            raise
        except OSError as e:
            errors.append(f"{way}: {e}")
            continue
        if errors and on_fallback:
            on_fallback(way, "; ".join(errors))
        return result
    raise OSError("; ".join(errors))
