"""Процессы ОС через psutil: запущенные, дерево процессов, владельцы сокетов, строка запуска. Работает и вне Windows."""
from __future__ import annotations

import ipaddress
import shlex
import socket
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import psutil

from . import winapi

_paths: dict[tuple[int, float], str] = {}  # tree в Windows: (pid, время запуска) → путь, читается раз на процесс
_snapshot: tuple[list, dict] = ([], {})  # tree: последний снимок и его дерево
_tree_lock = threading.Lock()


@dataclass(frozen=True)
class Node:
    """Процесс в дереве: родитель, имя exe, путь (пусто — нет доступа), время запуска (PID завершившегося родителя
    может достаться другому процессу — он запущен позже потомка; единицы — свои у каждой ОС)."""
    ppid: int
    name: str
    path: str
    started: float


def running() -> list[tuple[str, str]]:
    """Запущенные процессы: (имя exe, полный путь). Путь пустой, если к процессу нет доступа."""
    return [(p.info["name"], p.info["exe"] or "") for p in psutil.process_iter(["name", "exe"]) if p.info["name"]]


def _image_path(pid: int) -> str:
    try:
        return psutil.Process(pid).exe()
    except psutil.Error:
        return ""


def tree() -> dict[int, Node]:
    """Запущенные процессы: pid → Node. В Windows — одним системным вызовом (winapi.process_list), путь — только
    у нового процесса; вне Windows — psutil. Процессы те же — прежний объект: сравнивать с ним через is."""
    global _snapshot
    with _tree_lock:
        if winapi.IS_WINDOWS:
            rows = winapi.process_list()
        else:
            rows = [(p.pid, p.info["ppid"] or 0, p.info["name"] or "", p.info["create_time"] or 0.0,
                     p.info["exe"] or "") for p in psutil.process_iter(["ppid", "name", "exe", "create_time"])]
        if rows == _snapshot[0]:
            return _snapshot[1]
        out = {}
        if winapi.IS_WINDOWS:
            seen = set()
            for pid, ppid, name, started in rows:
                key = (pid, started)
                if key not in _paths:
                    _paths[key] = _image_path(pid) if name else ""
                seen.add(key)
                out[pid] = Node(ppid, name, _paths[key], started)
            for key in _paths.keys() - seen:
                del _paths[key]
        else:
            out = {pid: Node(ppid, Path(exe).name if exe else name, exe, started)
                   for pid, ppid, name, started, exe in rows}
        _snapshot = rows, out
        return out


def lineage(tree: dict[int, Node], pid: int) -> tuple[tuple[int, float], ...]:
    """Предки процесса из tree от родителя вверх: (pid, время запуска). Родитель, запущенный позже потомка, — чужой
    процесс с освободившимся PID: цепочка на нём обрывается. pid нет в tree — пусто."""
    out, seen, node = [], {pid}, tree.get(pid)
    while node and (ppid := node.ppid) in tree and ppid not in seen:
        parent = tree[ppid]
        if parent.started > node.started:
            break
        out.append((ppid, parent.started))
        seen.add(ppid)
        node = parent
    return tuple(out)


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
