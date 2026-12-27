"""Повторный запуск упавшего процесса ядра: паузы растут, после стабильной работы — снова с первой."""
from __future__ import annotations

import math
import time

_DELAYS = (1, 2, 4, 8, 16, 30)  # с; дальше — последняя
_STABLE_AFTER = 60  # с работы без сбоев — паузы снова с первой


class Backoff:
    """Когда запускать процесс снова. Без своей блокировки: вызывается под блокировкой владельца."""

    def __init__(self, delays: tuple[int, ...] = _DELAYS) -> None:
        self._delays = delays
        self._retry_at = math.inf  # когда пробовать снова; inf — не пробовать
        self._attempt = 0
        self._started_at = math.inf

    @property
    def due(self) -> bool:
        return self.left <= 0

    @property
    def left(self) -> float:
        """Сколько ждать до следующей попытки, с; inf — её не будет."""
        return max(self._retry_at - time.monotonic(), 0)

    def reset(self) -> None:
        """Запуск по команде: паузы снова с первой."""
        self._attempt = 0

    def started(self) -> None:
        self._started_at, self._retry_at = time.monotonic(), math.inf

    def running(self) -> None:
        """Процесс жив (проверка watchdog): после _STABLE_AFTER с работы паузы снова с первой."""
        if time.monotonic() - self._started_at > _STABLE_AFTER:
            self._attempt = 0

    def failed(self) -> int:
        """Сбой: следующая попытка через паузу. Возвращает её, с."""
        delay = self._delays[min(self._attempt, len(self._delays) - 1)]
        self._attempt += 1
        self._started_at, self._retry_at = math.inf, time.monotonic() + delay
        return delay

    def give_up(self) -> None:
        """Повтор не поможет (нет файла, неверный конфиг): до запуска по команде."""
        self._started_at, self._retry_at = math.inf, math.inf
