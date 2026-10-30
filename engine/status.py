"""Состояние процесса ядра (xray или sing-box) — общее для служб и GUI."""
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
