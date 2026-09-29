"""Данные запуска: что запускать и результат разовой команды."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Executable:
    """Исполняемый файл и окружение, в котором запускаются все его процессы."""
    path: str
    cwd: str | None = None
    env: dict[str, str] | None = None


@dataclass
class Result:
    code: int
    out: str
    err: str
