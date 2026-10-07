"""Процессы ОС через psutil: запущенные, владельцы сокетов, строка запуска. Работает и вне Windows."""
from __future__ import annotations

import ipaddress
import shlex
import socket
import subprocess
import sys

import psutil


def running() -> list[tuple[str, str]]:
    """Запущенные процессы: (имя exe, полный путь). Путь пустой, если к процессу нет доступа."""
    return [(p.info["name"], p.info["exe"] or "") for p in psutil.process_iter(["name", "exe"]) if p.info["name"]]


def socket_owners() -> dict[tuple[str, str, int], int]:
    """Локальные сокеты TCP и UDP → PID: (tcp|udp, адрес, порт) → pid; адрес "" — сокет на всех адресах.
    Нет прав на таблицу (macOS без root) — пусто."""
    try:
        conns = psutil.net_connections("inet")
    except psutil.Error:
        return {}
    out = {}
    for c in conns:
        if not (c.pid and c.laddr):
            continue
        try:
            ip = ipaddress.ip_address(c.laddr.ip)
        except ValueError:
            continue
        net = "tcp" if c.type == socket.SOCK_STREAM else "udp"
        out[(net, "" if ip.is_unspecified else str(ip), c.laddr.port)] = c.pid
    return out


def command_line(pid: int) -> str:
    """Строка запуска процесса; нет доступа (процесс с правами выше) или он завершился — пусто. В Windows psutil
    разбирает строку на аргументы, здесь она собирается обратно: кавычки могут отличаться от исходных."""
    try:
        args = psutil.Process(pid).cmdline()
    except psutil.Error:
        return ""
    return subprocess.list2cmdline(args) if sys.platform == "win32" else shlex.join(args)
