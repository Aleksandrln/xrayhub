"""Страница «Соединения»: активные соединения sing-box из Clash API, разрыв выбранного или всех."""
from __future__ import annotations

from datetime import timedelta
from pathlib import PurePath, PureWindowsPath
from typing import TYPE_CHECKING

import slint

from gui.kit.texts import T
from gui.kit.theme import fmt_bytes, fmt_speed
from gui.kit.ui import Rows

if TYPE_CHECKING:
    from gui.window import MainWindow

_REFRESH = timedelta(milliseconds=1500)


def _process(path: str) -> str:
    return (PureWindowsPath(path) if "\\" in path else PurePath(path)).name if path else "—"


def _host(meta: dict) -> str:
    host = meta.get("host") or meta.get("destinationIP") or ""
    return f"{host}:{meta.get('destinationPort', '')}" if host else "—"


def _outbound(chains: list[str]) -> str:
    tag = chains[0] if chains else ""
    return T.conns.port.format(port=tag.removeprefix("port-")) if tag.startswith("port-") else tag


class ConnectionsPage:
    """Опрашивает Clash API, только пока страница на экране."""

    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._rows = Rows()
        self._ids: list[str] = []  # id соединения строки таблицы
        win.ui.Conns.rows = self._rows
        win.bind(win.ui.Conns, close=self._on_close, close_all=self._on_close_all)
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, _REFRESH, self._on_tick)

    def poll(self) -> None:
        self._win.ctrl.poll_connections()

    def show(self) -> None:
        """Данные контроллера → таблица. Порядок строк — как отдаёт Clash API, меняются только изменённые."""
        ctrl = self._win.ctrl
        conns = ctrl.conns.items
        if ctrl.tun.api is None:
            summary = T.conns.off
        else:
            up, down = ctrl.conns.traffic.up, ctrl.conns.traffic.down
            summary = T.conns.summary.format(count=len(conns), up=fmt_speed(up), down=fmt_speed(down))
        self._win.ui.Conns.summary = summary
        rows, self._ids = [], []
        for i, c in enumerate(conns):
            meta = c.get("metadata") or {}
            values = (_process(meta.get("processPath", "")), _host(meta), _outbound(c.get("chains") or []),
                      fmt_bytes(c.get("upload", 0)), fmt_bytes(c.get("download", 0)), c.get("rule", ""))
            rows.append([{"text": v} for v in values])
            self._ids.append(c.get("id", str(i)))
        self._rows.show(rows)

    # --- обработчики ---

    def _on_tick(self) -> None:
        if self._win.visible and self._win.page() == "conns":
            self.poll()

    def _on_close(self, row: int) -> None:
        if 0 <= row < len(self._ids):
            self._win.ctrl.close_connections([self._ids[row]])

    def _on_close_all(self) -> None:
        self._win.ctrl.close_connections()
