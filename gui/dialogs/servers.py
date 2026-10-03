"""Панель серверов поверх меню или диалога: «Все серверы…», «Закрепить сервер», выбор сервера автогруппы."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import slint

from app.models import Group
from common.parser.models import Server
from gui.kit.texts import T
from gui.kit.theme import split_flag
from gui.present import rule_title, source_title
from .rows import fastest, row_height, server_row, target_row

if TYPE_CHECKING:
    from gui.window import MainWindow

_FAST_AUTO = 4      # быстрых по пингу серверов в выборе сервера автогруппы
_WARN_H = 62   # плашка внизу панели с отступом (ServerPanel в dialogs.slint)
_ALL = "*"     # строка «Все серверы»


class ServerPanel:
    """Поиск, заголовок подписки (число серверов, свернуть), под ним её серверы с флагом и пингом."""

    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._pick: Callable[[Server], None] | None = None
        self._rows: list[Server | str | None] = []    # сервер строки, id подписки заголовка, _ALL или None (подпись)
        self._folded: set[str] = set()                # свёрнутые подписки (до выхода из приложения)
        self._marks: dict[tuple[str, str], dict] = {}  # (подписка, id сервера) → поля его строки
        self._quick: Group | None = None              # выбор сервера этой автогруппы
        self._merge = False                           # плашка о слиянии с автогруппой сервера
        self._wide = False                            # быстрые сменились списком по подпискам
        win.bind(self._g, server_edited=self._on_edited, server_pick=self._on_pick)

    def open(self, marks: dict[tuple[str, str], dict], on_pick: Callable[[Server], None],
             quick: Group | None = None, merge: bool = False) -> None:
        """marks — поля строк отдельных серверов; quick — сначала быстрые для автогруппы. Высота панели — по
        списку без поиска."""
        self._marks, self._pick = marks, on_pick
        self._quick, self._merge, self._wide = quick, merge, False
        self._g.server_search = ""
        self._g.server_warn = ""
        if height := self._show():
            self._g.server_height = height
            self._g.server_panel = True

    def close(self) -> None:
        self._g.server_panel = False
        self._g.server_warn = ""

    def _show(self) -> int:
        """Строки по поиску (имя, код страны, подписка); возвращает их высоту (0 — серверов нет).
        При поиске подписки развёрнуты: свёрнутая спрятала бы найденное; у автогруппы — без заголовков."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        q = self._g.server_search.strip().lower()
        rows: list[dict] = []
        self._rows = []

        def add(entry: Server | str | None, row: dict) -> None:
            self._rows.append(entry)
            rows.append(row)

        quick = self._quick and not self._wide and not q
        if quick:
            self._quick_rows(add)
        for sid in [] if quick else store.sources():
            servers = store.servers.get(sid, [])
            whole = q in source_title(ctrl, sid).lower()
            found = [s for s in servers if whole or q in s.name.lower() or q == split_flag(s.name)[0].lower()]
            if not found:
                continue
            folded = not q and sid in self._folded
            if not (self._quick and q):
                add(sid, target_row(kind="head", title=source_title(ctrl, sid), collapsed=folded, disabled=bool(q),
                                    right=f"{len(found)} / {len(servers)}" if q else str(len(servers))))
            for srv in [] if folded else found:
                add(srv, server_row(ctrl, srv) | self._marks.get((srv.source, srv.id), {}) | self._auto_marks(srv))
        self._g.server_items = slint.ListModel(rows)
        return sum(map(row_height, rows)) + (_WARN_H if any(r["warn"] for r in rows) else 0)

    def _quick_rows(self, add: Callable[[Server | str | None, dict], None]) -> None:
        """Текущий сервер автогруппы, _FAST_AUTO быстрых по пингу и «Все серверы»."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        cur = store.resolve(self._quick)
        add(None, target_row(kind="label", title=T.target.quick))
        if cur:
            add(cur, server_row(ctrl, cur, T.target.current.format(sub=source_title(ctrl, cur.source)), current=True))
        for srv in fastest(ctrl, _FAST_AUTO, lambda s: s is cur):
            other = store.auto_group(srv)
            detail = T.target.auto_detail.format(sub=source_title(ctrl, srv.source), port=other.port,
                                                 apps=", ".join(rule_title(r) for r in store.rules_of(other))) \
                if other else source_title(ctrl, srv.source)
            add(srv, server_row(ctrl, srv, detail) | self._auto_marks(srv))
        add(_ALL, target_row(kind="more", title=T.target.all_servers))

    def _auto_marks(self, srv: Server) -> dict:
        """Выбор сервера автогруппы: текущий отмечен; у сервера другой автогруппы — плашка о слиянии."""
        store, g = self._win.ctrl.store, self._quick
        if not g:
            return {}
        if store.resolve(g) is srv:
            return {"current": True}
        other = store.auto_group(srv)
        if not (self._merge and other):
            return {}
        return {"warn": T.target.merge.format(server=split_flag(srv.name)[1] or srv.name, port=other.port,
                                              current=g.port)}

    # --- обработчики ---

    def _on_edited(self, _text: str) -> None:
        self._show()

    def _on_pick(self, index: int) -> None:
        """Сервер — выбор; заголовок подписки — свернуть или развернуть её (высота панели — по новому списку)."""
        if not 0 <= index < len(self._rows) or (row := self._rows[index]) is None:
            return
        if row == _ALL:
            self._wide = True
            self._g.server_height = self._show()
            return
        if isinstance(row, str):
            self._folded ^= {row}
            self._g.server_height = self._show()
            return
        self.close()
        if self._pick:
            self._pick(row)
