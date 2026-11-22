"""Состояние процесса ядра (xray или sing-box) и трафик портов — общие для служб и GUI."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum


class State(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    FAILED = "failed"


class CoreEvent(StrEnum):
    """Событие процесса ядра подписчику (службе): on_event(вид, данные)."""
    STATE = "state"   # {"state": State, "detail": str}
    LOG = "log"       # {"line": str} — вывод ядра с префиксом [xray] / [sing-box]
    STATS = "stats"   # xray: {"ports": {порт: PortStats}, "sys": dict}
    PORT = "port"     # xray: {"port": int, "ok": bool, "error": str} — результат применения фрагмента
    FRONT = "front"   # передний процесс порта: {"port": int, "ok": bool, "error": str} — открыл порт или почему нет
    HUB = "hub"       # xray: {"port": int} — порт хаба занят при запуске, выбран новый


@dataclass(frozen=True)
class Status:
    """Состояние процесса и причина сбоя — событие "state"."""
    state: State = State.STOPPED
    detail: str = ""


@dataclass(frozen=True)
class PortStats:
    """Трафик порта xray за интервал между событиями "stats" ядра."""
    up: float = 0.0       # Б/с
    down: float = 0.0
    up_bytes: int = 0     # Б за интервал
    down_bytes: int = 0
