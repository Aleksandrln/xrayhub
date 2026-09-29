"""Проверка задержки: HTTP-запрос через локальный порт (как «Тест пинга» в Happ)."""
from __future__ import annotations

import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable
from urllib.parse import urlsplit

from xrayhub.common.runtime.xray import Xray, free_port
from xrayhub.servers.links import Server
from . import xrayconf


def _status(sock: socket.socket) -> int:
    buf = b""
    while b"\r\n" not in buf and len(buf) < 1024:
        chunk = sock.recv(1024)
        if not chunk:
            break
        buf += chunk
    parts = buf.split(b" ", 2)
    return int(parts[1]) if len(parts) > 1 and parts[0].startswith(b"HTTP/") and parts[1].isdigit() else 0


def delay_ms(port: int, url: str = xrayconf.DEFAULT_PROBE_URL, timeout: float = 6.0) -> int | None:
    """Время HTTP-запроса через 127.0.0.1:port в режиме HTTP-прокси (inbound mixed).
    Свой клиент на сокетах: urllib учитывает NO_PROXY и исключения прокси Windows и может
    пойти мимо порта. None — сервер недоступен (xray отвечает 503 или рвёт соединение)."""
    u = urlsplit(url)
    host = u.hostname or ""
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    t0 = time.perf_counter()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as raw:
            raw.settimeout(timeout)
            sock: socket.socket = raw
            if u.scheme == "https":
                target = f"{host}:{u.port or 443}"
                raw.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
                if _status(raw) != 200:
                    return None
                sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
                request = f"GET {path} HTTP/1.1\r\n"
            else:
                request = f"GET http://{u.netloc}{path} HTTP/1.1\r\n"
            sock.sendall((request + f"Host: {u.netloc}\r\nUser-Agent: XrayHub\r\nConnection: close\r\n\r\n").encode())
            code = _status(sock)
            elapsed = time.perf_counter() - t0
            if not 200 <= code < 400:
                return None
    except (OSError, ValueError):
        return None
    return round(elapsed * 1000)


def ping_servers(xray: str, servers: Iterable[Server], on_result: Callable[[str, int | None], None],
                 url: str = xrayconf.DEFAULT_PROBE_URL, parallel: int = 16) -> None:
    """Пинг любых серверов без привязки к портам: временный процесс xray, у каждого сервера свой порт."""
    pairs, bad = [], []
    for s in servers:
        try:
            pairs.append((s, xrayconf.fragment(s, free_port(), 0)))
        except (ValueError, KeyError, TypeError):
            bad.append(s)
    for s in bad:
        on_result(s.id, None)
    if not pairs:
        return
    with Xray(xray) as x:
        x.start(xrayconf.batch_config([f for _, f in pairs], url))
        # xray открывает inbounds по порядку конфига: слушает последний — готовы все.
        if not x.wait_until(lambda: _listening(pairs[-1][1].port), 10, 0.1):
            for s, _ in pairs:
                on_result(s.id, None)
            return
        with ThreadPoolExecutor(parallel) as pool:
            futures = [pool.submit(lambda s=s, p=f.port: on_result(s.id, delay_ms(p, url))) for s, f in pairs]
    for fut in futures:
        fut.result()  # исключение из on_result — вызывающему, а не в непрочитанный Future


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False
