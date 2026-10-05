"""Соединения sing-box через Clash API: список и суммарная скорость."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from common.runtime.singbox import ClashApi, ClashError
from common.threads import ThreadPool

if TYPE_CHECKING:
    from app.controller import Emit


@dataclass(frozen=True)
class _Traffic:
    """Суммарная скорость, Б/с."""
    up: float = 0.0
    down: float = 0.0


@dataclass(frozen=True)
class _Totals:
    """Счётчики uploadTotal/downloadTotal на момент at (time.monotonic)."""
    at: float
    up: int
    down: int

    def speed(self, prev: _Totals) -> _Traffic:
        dt = max(self.at - prev.at, 1e-6)
        return _Traffic(max(self.up - prev.up, 0) / dt, max(self.down - prev.down, 0) / dt)


class Connections:
    """Один поток: опросы идут по очереди, скорость считается по приросту между соседними.
    /traffic — поток, одним запросом его не прочитать. Каждый опрос — событие "conns"."""

    def __init__(self, emit: Emit) -> None:
        self.items: list[dict] = []    # GET /connections → connections
        self.traffic = _Traffic()
        self.speeds: dict[str, _Traffic] = {}  # id соединения → скорость с прошлого опроса
        self._prev: _Totals | None = None
        self._emit = emit
        self._pool = ThreadPool("conns", 1, emit)

    def poll(self, api: ClashApi | None) -> None:
        if not api:
            self.items, self.traffic, self.speeds, self._prev = [], _Traffic(), {}, None
            self._emit("conns")
            return
        self._pool.submit(self._poll, api)

    def _poll(self, api: ClashApi) -> None:
        try:
            data = api.connections()
        except ClashError as e:
            self.items, self.speeds, self._prev = [], {}, None
            self._emit("log", f"[xrayhub] Clash API: {e}")
        else:
            now = _Totals(time.monotonic(), data.get("uploadTotal", 0), data.get("downloadTotal", 0))
            items = data.get("connections") or []
            if self._prev:
                self.traffic = now.speed(self._prev)
                old = {c.get("id"): c for c in self.items}
                self.speeds = {c.get("id", ""): _Totals(now.at, c.get("upload", 0), c.get("download", 0)).speed(
                    _Totals(self._prev.at, o.get("upload", 0), o.get("download", 0)))
                    for c in items if (o := old.get(c.get("id")))}
            self._prev = now
            self.items = items
        self._emit("conns")

    def disconnect(self, api: ClashApi | None, ids: list[str] | None = None) -> None:
        """Разорвать соединения по id; None — все."""
        if api:
            self._pool.submit(self._disconnect, api, ids)

    def _disconnect(self, api: ClashApi, ids: list[str] | None) -> None:
        try:
            for cid in ids if ids is not None else [""]:
                api.disconnect(cid)
        except ClashError as e:
            self._emit("error", f"Не удалось разорвать соединение: {e}")
        self._poll(api)

    def close(self) -> None:
        self._pool.close()
