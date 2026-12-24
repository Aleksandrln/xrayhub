"""Соединения на 127.0.0.1: локальные порты, API ядер, хаб xray, связь с посредником sing-box.

Запросы к локальным портам — только отсюда, не через urllib: он учитывает NO_PROXY и системный прокси
Windows и может отправить запрос мимо порта."""
from __future__ import annotations

import base64
import contextlib
import json
import secrets
import socket
import threading
import uuid
from typing import Iterator

lazy import http.client
lazy import urllib3

from . import winapi

HOST = "127.0.0.1"
MAX_PORT = 65535
PORT_LOGIN = "xrayhub"  # логин портов групп, пароль — Settings.port_password
REFUSE_USER = "refuse"  # пользователь хаба xray: его трафик — outbound refuse (отказ UDP sing-box, сеанс держится)
_REDIRECTS = 5   # GitHub: файл релиза — переадресация на release-assets.githubusercontent.com

_port_password = ""


def addr(port: int) -> str:
    return f"{HOST}:{port}"


def user_id(secret: str, login: str) -> str:
    """UUID пользователя VLESS хаба xray: один и тот же у xray (учётная запись) и у клиентов (передний процесс
    порта, sing-box), секрет — на сеанс приложения."""
    return str(uuid.uuid5(uuid.uuid5(uuid.NAMESPACE_OID, secret), login))


def use_port_password(password: str) -> None:
    """Пароль портов групп для запросов самой программы через них; "" — порты без пароля."""
    global _port_password
    _port_password = password


def port_auth() -> dict[str, str]:
    """Заголовок запроса через порт группы как HTTP-прокси; {} — порты без пароля."""
    if not _port_password:
        return {}
    login = base64.b64encode(f"{PORT_LOGIN}:{_port_password}".encode()).decode()
    return {"Proxy-Authorization": f"Basic {login}"}


def connect(port: int, timeout: float) -> socket.socket:
    """OSError — порт не отвечает."""
    return socket.create_connection((HOST, port), timeout=timeout)


def listen() -> socket.socket:
    """Слушающий сокет на порту, выбранном системой."""
    return socket.create_server((HOST, 0))


def listening(port: int, timeout: float = 0.3) -> bool:
    try:
        with connect(port, timeout):
            return True
    except OSError:
        return False


def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def port_free(port: int) -> bool:
    """Занят ли порт слушающим сокетом. На POSIX SO_REUSEADDR — как у Go/xray, иначе порт
    в TIME_WAIT после недавних соединений ложно считается занятым. На Windows SO_REUSEADDR
    разрешает перехват чужого порта, поэтому там обычный bind."""
    with socket.socket() as s:
        if not winapi.IS_WINDOWS:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, port))
            return True
        except OSError:
            return False


def http_request(port: int, method: str, path: str, headers: dict[str, str],
                 timeout: float = 3, body: bytes | None = None) -> tuple[int, bytes]:
    """(код, тело) ответа. OSError — нет связи."""
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request(method, path, body, headers=headers)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


@contextlib.contextmanager
def proxied_get(port: int, url: str, headers: dict[str, str],
                timeout: float) -> Iterator[urllib3.BaseHTTPResponse]:
    """GET url через порт как HTTP-прокси (inbound mixed): HTTPS — туннелем CONNECT, переадресации на другие хосты —
    тоже через порт. urllib3 не читает NO_PROXY и системный прокси. Тело читать внутри with. Ответ с любым кодом —
    r.status; OSError — нет связи, обрыв при чтении."""
    with urllib3.ProxyManager(f"http://{addr(port)}", timeout=urllib3.Timeout(timeout), proxy_headers=port_auth(),
                              retries=urllib3.Retry(_REDIRECTS, connect=0, read=0, other=0, status=0)) as pool:
        try:
            r = pool.request("GET", url, headers=headers, preload_content=False)
            try:
                yield r
            finally:
                r.release_conn()
        except urllib3.exceptions.HTTPError as e:
            raise OSError(str(getattr(e, "reason", None) or e)) from e


class JsonLines:
    """Сообщения — строки JSON по сокету. send — из любого потока, чтение — recv или итерация до EOF.
    Таймаут чтения — таймаут сокета."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._file = sock.makefile("rwb")
        self._lock = threading.Lock()

    def send(self, msg: dict) -> None:
        """OSError — связь потеряна."""
        data = json.dumps(msg, ensure_ascii=False).encode() + b"\n"
        with self._lock:
            self._file.write(data)
            self._file.flush()

    def recv(self) -> dict | None:
        """None — другая сторона закрыла сокет. OSError, ValueError (не JSON)."""
        raw = self._file.readline()
        return json.loads(raw) if raw else None

    def __iter__(self) -> Iterator[dict]:
        while (msg := self.recv()) is not None:
            yield msg

    def close(self) -> None:
        # shutdown, а не только close: makefile держит сокет открытым, другая сторона не увидела бы EOF
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            self._file.close()
        self.sock.close()


def accept(srv: socket.socket, token: str) -> tuple[JsonLines, dict]:
    """Подключение, чьё первое сообщение содержит token, и само сообщение; чужие закрываются. OSError — таймаут
    ожидания srv."""
    while True:
        conn, _ = srv.accept()
        conn.settimeout(10)
        link = JsonLines(conn)
        try:
            msg = link.recv()
        except (OSError, ValueError):
            msg = None
        if isinstance(msg, dict) and secrets.compare_digest(str(msg.get("token")).encode(), token.encode()):
            conn.settimeout(None)
            return link, msg
        link.close()
