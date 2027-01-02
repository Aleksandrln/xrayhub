"""Проверка задержки: HTTP-запрос через локальный порт (как «Тест пинга» в Happ)."""
from __future__ import annotations

import contextlib
import ipaddress
import select
import socket
import ssl
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable
from urllib.parse import SplitResult, urlsplit

from common import loopback
from common.events import Event
from common.parser.models import Server
from common.threads import ThreadPool, join
from . import config as xray_config
from .program import Xray, start_error

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

_CHECKING = -1   # theme.ping_text показывает «…»
_VLESS_REPLY = 2  # байт заголовка ответа VLESS: версия и длина дополнений, за ними — данные сайта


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

    @property
    def answered(self) -> bool:
        """Сервер прокси отвечает, хотя бы и ошибкой сайта; 503 — от xray: до сервера или сайта не дошло."""
        return self.code not in (0, 503)


def _site_port(url: SplitResult) -> int:
    return url.port or (443 if url.scheme == "https" else 80)


def _page_request(url: SplitResult, proxy_headers: str | None = None) -> bytes:
    """Запрос страницы; proxy_headers — HTTP-прокси: полный адрес и заголовки для него, None — самому сайту."""
    path = (url.path or "/") + (f"?{url.query}" if url.query else "")
    start = f"GET {path} HTTP/1.1\r\n" if proxy_headers is None else \
        f"GET http://{url.netloc}{path} HTTP/1.1\r\n{proxy_headers}"
    return f"{start}Host: {url.netloc}\r\nUser-Agent: XrayHub\r\nConnection: close\r\n\r\n".encode()


def check_url(url: str, port: int = 0, timeout: float = 6.0) -> UrlCheck:
    """GET url напрямую (port 0) или через 127.0.0.1:port в режиме HTTP-прокси (inbound mixed). Свой клиент
    на сокетах (см. common.loopback): системный прокси и NO_PROXY не учитываются."""
    u = urlsplit(url)
    host = u.hostname or ""
    tls = u.scheme == "https"
    auth = "".join(f"{k}: {v}\r\n" for k, v in loopback.port_headers.items())
    t0 = time.perf_counter()
    try:
        raw = loopback.connect(port, timeout) if port else \
            socket.create_connection((host, _site_port(u)), timeout)
        with raw:
            raw.settimeout(timeout)
            sock: socket.socket = raw
            if tls:
                if port:
                    target = f"{host}:{_site_port(u)}"
                    raw.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n{auth}\r\n".encode())
                    if (code := _status(raw)) != 200:
                        return UrlCheck(None, code)
                sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            sock.sendall(_page_request(u, auth if port and not tls else None))
            code = _status(sock)
            elapsed = time.perf_counter() - t0
    except (OSError, ValueError) as e:
        return UrlCheck(None, 0, str(e) or type(e).__name__)
    return UrlCheck(round(elapsed * 1000) if 200 <= code < 400 else None, code)


def _first_data(url: SplitResult) -> bytes:
    """Чем начать разговор с сайтом: запрос, у https — ClientHello."""
    if url.scheme != "https":
        return _page_request(url)
    out = ssl.MemoryBIO()
    tls = ssl.create_default_context().wrap_bio(ssl.MemoryBIO(), out, server_hostname=url.hostname)
    with contextlib.suppress(ssl.SSLWantReadError):
        tls.do_handshake()
    return out.read()


def _vless_header(url: SplitResult, user_id: str) -> bytes:
    """Запрос TCP к сайту url: версия, UUID, дополнений нет, команда, порт и адрес. ValueError — адрес не тот."""
    host = url.hostname or ""
    try:
        ip = ipaddress.ip_address(host)
        address = (b"\1" if ip.version == 4 else b"\3") + ip.packed
    except ValueError:
        name = host.encode("idna")
        address = b"\2" + bytes([len(name)]) + name
    return b"\0" + uuid.UUID(user_id).bytes + b"\0\1" + _site_port(url).to_bytes(2) + address


def hub_answers(url: str, hub_port: int, user_id: str, timeout: float = 6.0,
                slow: tuple[float, Callable[[], None]] | None = None) -> bool:
    """Пришло ли хоть что-то от сайта url через сервер группы: запрос прямо в хаб под пользователем user_id, без
    переднего процесса. slow — (с, что сделать, если за это время ответа нет); запрос при этом продолжается."""
    got, until = 0, time.monotonic() + timeout
    try:
        u = urlsplit(url)
        request = _vless_header(u, user_id) + _first_data(u)
        with loopback.connect(hub_port, timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(request)
            if slow and not select.select([sock], [], [], slow[0])[0]:
                slow[1]()
                sock.settimeout(max(until - time.monotonic(), 0.1))
            while got <= _VLESS_REPLY and (data := sock.recv(1024)):
                got += len(data)
    except (OSError, ValueError):
        return False
    return got > _VLESS_REPLY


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
        self.submit(self._check_servers, list(servers), dict(ports or {}), self._begin(servers), xray, url, done)

    def check_now(self, servers: list[Server], xray: str, url: str, ports: dict[str, int]) -> bool:
        """Автоматическая проверка: ждёт итог — из фонового потока вызывающего; возвращает checked. Прежний пинг виден
        до нового: пользователь её не запускал, и пропавшие цифры его пугали бы."""
        return self._check_all(servers, ports, None, xray, url)

    def alive(self, server_id: str) -> bool:
        """Ответил на последний пинг."""
        ms = self.ms.get(server_id)
        return ms is not None and ms != _CHECKING

    def online(self, xray: str, url: str) -> bool:
        """Ответ на запрос мимо серверов — через временный xray, а не своим сокетом: xray роутер всегда ведёт напрямую,
        а запрос самой программы ушёл бы по «Все остальные», то есть, возможно, в тот же неработающий сервер."""
        port = loopback.free_port()
        with Xray(xray) as x:
            try:
                x.start(xray_config.batch_config({port: xray_config.direct_fragment()}, url))
            except OSError:
                return False
            return x.wait_until(lambda: loopback.listening(port), 10, 0.1) and check_url(url, port).answered

    def _begin(self, servers: list[Server]) -> dict[str, int | None]:
        """Серверы — «идёт проверка»; возвращает прежние значения."""
        prev = {s.id: self.ms[s.id] for s in servers if s.id in self.ms}
        for s in servers:
            self._set(s.id, _CHECKING)
        return prev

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
        join([self._requests.submit(run, i, way) for i, way in enumerate(ways)])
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

    def _check_all(self, servers: list[Server], ports: dict[str, int], prev: dict[str, int | None] | None, xray: str,
                   url: str) -> bool:
        """False — временный xray не запустился. prev — что вернуть тогда; None — значения не менялись."""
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
                if prev is not None:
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
        join([self._requests.submit(self._check_port, sid, port, url) for sid, port in targets])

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
