"""Проверка задержки: HTTP-запрос через локальный порт (как «Тест пинга» в Happ)."""
from __future__ import annotations

import socket
import ssl
import time
from concurrent.futures import wait
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable
from urllib.parse import urlsplit

from common import loopback
from common.events import Event
from common.parser.models import Server
from common.threads import ThreadPool
from . import config as xray_config
from .program import Xray, start_error

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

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


@dataclass(frozen=True)
class UrlCheck:
    """Итог запроса: ms — время до статуса ответа, None — нет ответа 2xx/3xx; code — HTTP-код, 0 — ответа нет;
    error — ошибка сети или TLS."""
    ms: int | None
    code: int
    error: str = ""


def check_url(url: str, port: int = 0, timeout: float = 6.0) -> UrlCheck:
    """GET url напрямую (port 0) или через 127.0.0.1:port в режиме HTTP-прокси (inbound mixed). Свой клиент
    на сокетах (см. common.loopback): системный прокси и NO_PROXY не учитываются."""
    u = urlsplit(url)
    host = u.hostname or ""
    tls = u.scheme == "https"
    auth = "".join(f"{k}: {v}\r\n" for k, v in loopback.port_headers.items())
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    t0 = time.perf_counter()
    try:
        raw = loopback.connect(port, timeout) if port else \
            socket.create_connection((host, u.port or (443 if tls else 80)), timeout)
        with raw:
            raw.settimeout(timeout)
            sock: socket.socket = raw
            if tls:
                if port:
                    target = f"{host}:{u.port or 443}"
                    raw.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n{auth}\r\n".encode())
                    if (code := _status(raw)) != 200:
                        return UrlCheck(None, code)
                sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            request = f"GET http://{u.netloc}{path} HTTP/1.1\r\n{auth}" if port and not tls \
                else f"GET {path} HTTP/1.1\r\n"
            request += f"Host: {u.netloc}\r\nUser-Agent: XrayHub\r\nConnection: close\r\n\r\n"
            sock.sendall(request.encode())
            code = _status(sock)
            elapsed = time.perf_counter() - t0
    except (OSError, ValueError) as e:
        return UrlCheck(None, 0, str(e) or type(e).__name__)
    return UrlCheck(round(elapsed * 1000) if 200 <= code < 400 else None, code)


class Pings(ThreadPool):
    """Задержка серверов: проверки списков — в пуле «ping», запросы через порты — в общем пуле «ping-port» (не больше
    parallel одновременно на все проверки). ms: server_id → мс; None — недоступен, _CHECKING — идёт проверка.
    Каждое изменение ms — post_event(Event.PING, server_id)."""

    def __init__(self, post_event: Callable[..., None], workers: int = 4, parallel: int = 16) -> None:
        super().__init__("ping", workers, post_event)
        self.ms: dict[str, int | None] = {}
        self._requests = ThreadPool("ping-port", parallel, post_event)

    def check(self, servers: list[Server], xray: str, url: str = xray_config.DEFAULT_PROBE_URL,
              done: Callable[[bool], None] | None = None, ports: dict[str, int] | None = None) -> None:
        """Запрос к url через каждый сервер. ports — server_id → порт основного ядра, где сервер уже работает:
        через этот порт; остальные — временный процесс xray, у каждого сервера свой порт.
        xray не запустился (OSError) — событие error, у серверов вне портов прежние значения.
        done(checked) — в потоке пула после проверки всех серверов; checked False — проверены не все
        (xray не запустился, сбой)."""
        prev = {s.id: self.ms[s.id] for s in servers if s.id in self.ms}
        for s in servers:
            self._set(s.id, _CHECKING)
        self.submit(self._check_servers, list(servers), dict(ports or {}), prev, xray, url, done)

    @staticmethod
    def _delay_ms(port: int, url: str = xray_config.DEFAULT_PROBE_URL, timeout: float = 6.0) -> int | None:
        """Время запроса через порт; None — сервер недоступен (xray отвечает 503 или рвёт соединение)."""
        return check_url(url, port, timeout).ms

    def check_urls(self, url: str, ways: list[AbstractContextManager[int]]) -> list[UrlCheck]:
        """Запрос к url каждым путём одновременно, в пуле ping-port; ждёт все. Путь открывает порт на время запроса:
        0 — напрямую, OSError — не открылся."""
        results = [UrlCheck(None, 0)] * len(ways)

        def run(i: int, way: AbstractContextManager[int]) -> None:
            try:
                with way as port:
                    results[i] = check_url(url, port)
            except OSError as e:
                results[i] = UrlCheck(None, 0, str(e))
        wait([self._requests.submit(run, i, way) for i, way in enumerate(ways)])
        return results

    def _check_port(self, server_id: str, port: int, url: str) -> None:
        self._set(server_id, self._delay_ms(port, url))

    def _check_servers(self, servers: list[Server], ports: dict[str, int], prev: dict[str, int | None], xray: str,
                       url: str, done: Callable[[bool], None] | None) -> None:
        checked = False
        try:
            checked = self._check_all(servers, ports, prev, xray, url)
        finally:
            if done:
                done(checked)

    def _check_all(self, servers: list[Server], ports: dict[str, int], prev: dict[str, int | None], xray: str,
                   url: str) -> bool:
        """False — временный xray не запустился."""
        targets = [(s.id, ports[s.id]) for s in servers if s.id in ports]
        ids: dict[int, str] = {}   # порт временного xray → id сервера
        batch: dict[int, xray_config.Fragment] = {}
        for s in servers:
            if s.id in ports:
                continue
            try:
                port = loopback.free_port()
                batch[port] = xray_config.fragment(s, str(port), 0)
                ids[port] = s.id
            except (ValueError, KeyError, TypeError):
                self._set(s.id, None)
        if not batch:
            self._probe(targets, url)
            return True
        started = True
        with Xray(xray) as x:
            try:
                x.start(xray_config.batch_config(batch, url))
            except OSError as e:
                started = False
                self._post_event(Event.ERROR, start_error(e))
                for sid in ids.values():
                    self._restore(sid, prev)
            else:
                # xray открывает inbounds по порядку конфига: слушает последний — готовы все.
                if x.wait_until(lambda: loopback.listening(next(reversed(ids))), 10, 0.1):
                    targets += [(sid, port) for port, sid in ids.items()]
                else:
                    for sid in ids.values():
                        self._set(sid, None)
            self._probe(targets, url)
        return started

    def _probe(self, targets: list[tuple[str, int]], url: str) -> None:
        """Пары (server_id, порт) — в пуле ping-port; возврат — когда проверены все."""
        wait([self._requests.submit(self._check_port, sid, port, url) for sid, port in targets])

    def _restore(self, server_id: str, prev: dict[str, int | None]) -> None:
        """Значение до проверки; другая проверка в это время не закончена (_CHECKING) — недоступен."""
        if server_id not in prev:
            self.ms.pop(server_id, None)
            self._post_event(Event.PING, server_id)
        else:
            self._set(server_id, None if prev[server_id] == _CHECKING else prev[server_id])

    def close(self) -> None:
        super().close()
        self._requests.close()

    def _set(self, server_id: str, ms: int | None) -> None:
        self.ms[server_id] = ms
        self._post_event(Event.PING, server_id)
