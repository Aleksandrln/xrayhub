"""Страница «Соединения»: активные соединения sing-box из Clash API, разрыв выбранных или всех."""
from __future__ import annotations

import tkinter as tk
from pathlib import PurePath, PureWindowsPath
from typing import TYPE_CHECKING

from gui.kit.cache import Cache
from gui.kit.texts import T
from gui.kit.theme import BG, MUTED, fmt_bytes, fmt_speed, px
from gui.kit.widgets import Table, header, label

if TYPE_CHECKING:
    from gui.window import MainWindow

_POLL_MS = 1500
_CONN_COLUMNS = [("process", T.conns.col_process, 150), ("host", T.conns.col_host, 240), ("out", T.conns.col_out, 90),
            ("up", T.conns.col_up, 80), ("down", T.conns.col_down, 80), ("rule", T.conns.col_rule, 300)]


def _process(path: str) -> str:
    return (PureWindowsPath(path) if "\\" in path else PurePath(path)).name if path else "—"


def _host(meta: dict) -> str:
    host = meta.get("host") or meta.get("destinationIP") or ""
    return f"{host}:{meta.get('destinationPort', '')}" if host else "—"


def _outbound(chains: list[str]) -> str:
    tag = chains[0] if chains else ""
    return T.conns.port.format(port=tag.removeprefix("port-")) if tag.startswith("port-") else tag


class ConnectionsPage(tk.Frame):
    """Опрашивает Clash API, только пока страница на экране."""

    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, bg=BG)
        self._win = win
        self._shown: dict[str, tuple] = {}  # iid строки → её значения в таблице
        self._props = Cache()
        self._build()
        self.after(_POLL_MS, self._on_tick)

    def _build(self) -> None:
        header(self, T.conns.title, (T.conns.close, self._on_close),
               (T.conns.close_all, self._on_close_all)).pack(fill="x", padx=px(18), pady=px(16, 6))
        self._summary = label(self, "", 9, MUTED, anchor="w")
        self._summary.pack(fill="x", padx=px(18), pady=px(0, 8))
        self._table = Table(self, _CONN_COLUMNS, selectmode="extended")
        self._table.pack(fill="both", expand=True, padx=px(18), pady=px(0, 18))

    def show(self) -> None:
        """Данные контроллера → таблица. Строки обновляются на месте, чтобы не сбрасывать выделение."""
        ctrl, tree = self._win.ctrl, self._table.tree
        conns = ctrl.conns.items
        if ctrl.tun.api is None:
            summary = T.conns.off
        else:
            up, down = ctrl.conns.traffic.up, ctrl.conns.traffic.down
            summary = T.conns.summary.format(count=len(conns), up=fmt_speed(up), down=fmt_speed(down))
        self._props.set(self._summary, text=summary)
        seen = set()
        for i, c in enumerate(conns):
            meta = c.get("metadata") or {}
            values = (_process(meta.get("processPath", "")), _host(meta), _outbound(c.get("chains") or []),
                      fmt_bytes(c.get("upload", 0)), fmt_bytes(c.get("download", 0)), c.get("rule", ""))
            cid = c.get("id", str(i))
            seen.add(cid)
            if cid not in self._shown:
                tree.insert("", "end", iid=cid, values=values)
            elif self._shown[cid] != values:
                tree.item(cid, values=values)
            self._shown[cid] = values
        if gone := [iid for iid in self._shown if iid not in seen]:
            tree.delete(*gone)
            for iid in gone:
                del self._shown[iid]

    # --- обработчики ---

    def _on_tick(self) -> None:
        if self.winfo_ismapped() and self._win.state() != "withdrawn":
            self._win.ctrl.poll_connections()
        self.after(_POLL_MS, self._on_tick)

    def _on_close(self) -> None:
        if ids := list(self._table.tree.selection()):
            self._win.ctrl.close_connections(ids)

    def _on_close_all(self) -> None:
        self._win.ctrl.close_connections()
