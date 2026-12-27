"""Состояние процесса ядра (xray или sing-box) и трафик групп — общие для служб и GUI."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Callable

from common import applog
from common.texts import T


class State(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    FAILED = "failed"


class CoreEvent(StrEnum):
    """Событие процесса ядра подписчику (службе): on_event(вид, данные)."""
    STATE = "state"   # поля Status
    LOG = "log"       # {"line": str} — вывод ядра с префиксом [xray] / [sing-box]
    STATS = "stats"   # xray: {"groups": {id группы: GroupStats}, "sys": dict}
    # xray: {"group": id, "ok": bool, "error": str, "detail": str — вывод xray, если ok False}: сервер группы применён
    SERVER = "server"
    FRONT = "front"   # передний процесс порта: {"port": int, "ok": bool, "error": str} — открыл порт или почему нет
    REJECTED = "rejected"  # роутер sing-box: {"error": str} — правила не приняты, действуют прежние
    HUB = "hub"       # xray: {"port": int} — порт хаба занят при запуске, выбран новый


type EventCb = Callable[[CoreEvent, dict], None]   # подписчик событий процесса (служба)


class CoreEvents:
    """События процесса ядра — подписчику, и текущее состояние процесса. Ошибка подписчика не роняет поток ядра —
    она в файле лога."""

    def __init__(self, on_event: EventCb) -> None:
        self._on_event = on_event
        self.state = State.STOPPED

    def send(self, kind: CoreEvent, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception as e:  # noqa: BLE001 — любая ошибка подписчика
            applog.crash(T.app.crash_event.format(kind=kind), e)

    def log(self, line: str) -> None:
        self.send(CoreEvent.LOG, {"line": line})

    def set_state(self, state: State, detail: str = "", retry: int = 0) -> None:
        self.state = state
        self.send(CoreEvent.STATE, {"state": state, "detail": detail, "retry": retry})


@dataclass(frozen=True)
class Status:
    """Состояние процесса и причина сбоя — событие "state"."""
    state: State = State.STOPPED
    detail: str = ""
    retry: int = 0  # с: через сколько роутер попробует снова; 0 — не будет; xray паузу не сообщает

    @property
    def reason(self) -> list[str]:
        """Причина коротко: первая строка — что случилось, последняя — вывод ядра с причиной; одинаковые — одна."""
        lines = self.detail.strip().splitlines()
        return list(dict.fromkeys((lines[0], lines[-1]))) if lines else []


@dataclass(frozen=True)
class GroupStats:
    """Трафик группы в xray за интервал между событиями "stats" ядра."""
    up: float = 0.0       # Б/с
    down: float = 0.0
    up_bytes: int = 0     # Б за интервал
    down_bytes: int = 0
