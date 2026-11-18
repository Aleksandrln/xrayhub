"""Состояние процесса ядра (xray или sing-box) и трафик портов — общие для служб и GUI."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class State(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    FAILED = "failed"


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
