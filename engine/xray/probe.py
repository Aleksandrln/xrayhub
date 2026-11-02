"""Проверка задержки: HTTP-запрос через локальный порт (как «Тест пинга» в Happ)."""
from __future__ import annotations

import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable
from urllib.parse import urlsplit

from common import loopback
from common.parser.models import Server
from common.threads import ThreadPool
from . import config as xray_config
from .program import Xray

_CHECKING = -1   # theme.ping_text показывает «…»


def _status(sock: socket.socket) -> int:
    buf = b""
    while b"\r\n" not in buf and len(buf) < 1024:
        chunk = sock.recv(1024)
        if not chunk:
            break
        buf += chunk
    parts = buf.split(b" ", 2)
    return int(parts[1]) if len(parts) > 1 and parts[0].startswith(b"HTTP/") and parts[1].isdigit() else 0


class Pings(ThreadPool):
    """Задержка серверов в пуле потоков «ping». ms: server_id → мс; None — недоступен, _CHECKING — идёт проверка.
    Каждое изменение ms — post_event("ping", server_id). check_xray(path) → (годен, что не так) — engine.exes."""

    def __init__(self, post_event: Callable[..., None], check_xray: Callable[[str], tuple[bool, str]],
                 workers: int = 4, parallel: int = 16) -> None:
        super().__init__("ping", workers, post_event)
        self._check_xray = check_xray
        self.ms: dict[str, int | None] = {}
        self._parallel = parallel   # проверок одновременно во временном xray

    def check(self, servers: list[Server], xray: str, url: str = xray_config.DEFAULT_PROBE_URL,
              done: Callable[[bool], None] | None = None, ports: dict[str, int] | None = None) -> None:
        """Запрос к url через каждый сервер. ports — server_id → порт основного ядра, где сервер уже работает:
        через этот порт; остальные — временный процесс xray, у каждого сервера свой порт.
        Не блокирует: xray проверяется в пуле, нет его — событие error, прежние значения возвращаются.
        done(checked) — в потоке пула после проверки всех серверов; checked False — проверены не все
        (нет xray, сбой)."""
        prev = {s.id: self.ms[s.id] for s in servers if s.id in self.ms}
        for s in servers:
            self._set(s.id, _CHECKING)
        self.submit(self._check_servers, list(servers), dict(ports or {}), prev, xray, url, done)

    @staticmethod
    def _delay_ms(port: int, url: str = xray_config.DEFAULT_PROBE_URL, timeout: float = 6.0) -> int | None:
        """Время HTTP-запроса через 127.0.0.1:port в режиме HTTP-прокси (inbound mixed).
        Свой клиент на сокетах (см. common.loopback).
        None — сервер недоступен (xray отвечает 503 или рвёт соединение)."""
        u = urlsplit(url)
        host = u.hostname or ""
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        t0 = time.perf_counter()
        try:
            with loopback.connect(port, timeout) as raw:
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
                request += f"Host: {u.netloc}\r\nUser-Agent: XrayHub\r\nConnection: close\r\n\r\n"
                sock.sendall(request.encode())
                code = _status(sock)
                elapsed = time.perf_counter() - t0
                if not 200 <= code < 400:
                    return None
        except (OSError, ValueError):
            return None
        return round(elapsed * 1000)

    def _check_port(self, server_id: str, port: int, url: str) -> None:
        self._set(server_id, self._delay_ms(port, url))

    def _check_servers(self, servers: list[Server], ports: dict[str, int], prev: dict[str, int | None], xray: str,
                       url: str, done: Callable[[bool], None] | None) -> None:
        checked = False
        try:
            ok = True
            if any(s.id not in ports for s in servers):
                ok, msg = self._check_xray(xray)
                if not ok:
                    self._post_event("error", msg)
                    for s in servers:
                        if s.id not in ports:
                            self._restore(s.id, prev)
                    servers = [s for s in servers if s.id in ports]
            self._check_all(servers, ports, xray, url)
            checked = ok
        finally:
            if done:
                done(checked)

    def _check_all(self, servers: list[Server], ports: dict[str, int], xray: str, url: str) -> None:
        targets = [(s.id, ports[s.id]) for s in servers if s.id in ports]
        pairs = []
        for s in servers:
            if s.id in ports:
                continue
            try:
                pairs.append((s, xray_config.fragment(s, loopback.free_port(), 0)))
            except (ValueError, KeyError, TypeError):
                self._set(s.id, None)
        if not pairs:
            self._probe(targets, url)
            return
        with Xray(xray) as x:
            x.start(xray_config.batch_config([f for _, f in pairs], url))
            # xray открывает inbounds по порядку конфига: слушает последний — готовы все.
            if x.wait_until(lambda: loopback.listening(pairs[-1][1].port), 10, 0.1):
                self._probe(targets + [(s.id, f.port) for s, f in pairs], url)
                return
        for s, _ in pairs:
            self._set(s.id, None)
        self._probe(targets, url)

    def _probe(self, targets: list[tuple[str, int]], url: str) -> None:
        """Пары (server_id, порт) — параллельно, не больше _parallel одновременно."""
        with ThreadPoolExecutor(self._parallel) as pool:
            futures = [pool.submit(self._check_port, sid, port, url) for sid, port in targets]
        for fut in futures:
            fut.result()  # исключение — в ThreadPool (событие error), а не в непрочитанный Future

    def _restore(self, server_id: str, prev: dict[str, int | None]) -> None:
        """Значение до проверки; другая проверка в это время не закончена (_CHECKING) — недоступен."""
        if server_id not in prev:
            self.ms.pop(server_id, None)
            self._post_event("ping", server_id)
        else:
            self._set(server_id, None if prev[server_id] == _CHECKING else prev[server_id])

    def _set(self, server_id: str, ms: int | None) -> None:
        self.ms[server_id] = ms
        self._post_event("ping", server_id)
