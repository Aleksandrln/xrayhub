"""Соединения на 127.0.0.1: локальные порты, API ядер, связь с посредником sing-box.

Запросы к локальным портам — только отсюда, не через urllib: он учитывает NO_PROXY и системный прокси
Windows и может отправить запрос мимо порта."""
from __future__ import annotations

import contextlib
import http.client
import json
import socket
import threading
from typing import Iterator

from . import winapi

HOST = "127.0.0.1"


def addr(port: int) -> str:
    return f"{HOST}:{port}"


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


def ipv6() -> bool:
    """IPv6 в системе работает."""
    try:
        with socket.socket(socket.AF_INET6) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


def http_request(port: int, method: str, path: str, headers: dict[str, str],
                 timeout: float = 3) -> tuple[int, bytes]:
    """(код, тело) ответа. OSError — нет связи."""
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request(method, path, headers=headers)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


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
