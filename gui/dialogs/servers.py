"""Панель серверов поверх меню или диалога: «Все серверы…», «Закрепить сервер», выбор сервера автогруппы."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.state.models import Group
from common.parser.models import Server
from gui.kit.menu import Fold, Item, ItemList, Label, MenuItem
from gui.kit.texts import T
from gui.kit.theme import split_flag
from gui.present import rule_title, source_title
from .rows import fastest, server_entry

if TYPE_CHECKING:
    from gui.window import MainWindow

_FAST_AUTO = 4      # быстрых по пингу серверов в выборе сервера автогруппы


class ServerPanel:
    """Поиск, заголовок подписки (число серверов, свернуть), под ним её серверы с флагом и пингом."""

    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._list = ItemList(self._g, "server_")
        self._pick: Callable[[Server], None] | None = None
        self._folded: set[str] = set()                # свёрнутые подписки (до выхода из приложения)
        self._marks: dict[tuple[str, str], dict] = {}  # (подписка, id сервера) → поля его пункта
        self._quick: Group | None = None              # выбор сервера этой автогруппы
        self._merge = False                           # плашка о слиянии с автогруппой сервера
        self._wide = False                            # быстрые сменились списком по подпискам
        win.bind(self._g, server_picked=self._list.on_pick, server_searched=self._list.on_search)

    def open(self, marks: dict[tuple[str, str], dict], on_pick: Callable[[Server], None],
             quick: Group | None = None, merge: bool = False) -> None:
        """marks — поля пунктов отдельных серверов (Item); quick — сначала быстрые для автогруппы. Высота панели —
        по списку без поиска."""
        self._marks, self._pick = marks, on_pick
        self._quick, self._merge, self._wide = quick, merge, False
        if height := self._list.show(self._items):
            self._g.server_height = height
            self._g.server_panel = True

    def close(self) -> None:
        self._g.server_panel = False

    def _items(self, query: str) -> list[MenuItem]:
        """Пункты по поиску (имя, код страны, подписка). При поиске подписки развёрнуты: свёрнутая спрятала бы
        найденное; у автогруппы — без заголовков."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        q = query.strip().lower()
        if self._quick and not self._wide and not q:
            return self._quick_items()
        items: list[MenuItem] = []
        for sid in store.catalog.sources():
            servers = store.catalog.servers.get(sid, [])
            whole = q in source_title(ctrl, sid).lower()
            found = [s for s in servers if whole or q in s.name.lower() or q == split_flag(s.name)[0].lower()]
            if not found:
                continue
            folded = not q and sid in self._folded
            if not (self._quick and q):
                items.append(Fold(source_title(ctrl, sid), lambda sid=sid: self._on_fold(sid),
                                  f"{len(found)} / {len(servers)}" if q else str(len(servers)), folded, bool(q)))
            items += [] if folded else [self._server(srv) for srv in found]
        return items

    def _quick_items(self) -> list[MenuItem]:
        """Текущий сервер автогруппы, _FAST_AUTO быстрых по пингу и «Все серверы»."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        cur = store.catalog.resolve(self._quick)
        items: list[MenuItem] = [Label(T.target.quick)]
        if cur:
            items.append(self._server(cur, T.target.current.format(sub=source_title(ctrl, cur.source))))
        for srv in fastest(ctrl, _FAST_AUTO, lambda s: s is cur):
            other = store.auto_group(srv)
            detail = T.target.auto_detail.format(sub=source_title(ctrl, srv.source), port=other.port,
                                                 apps=", ".join(rule_title(r) for r in store.rules.of(other))) \
                if other else source_title(ctrl, srv.source)
            items.append(self._server(srv, detail))
        items.append(Item(T.target.all_servers, self._on_wide, "server", panel=True))
        return items

    def _server(self, srv: Server, detail: str = "") -> Item:
        fields = server_entry(self._win.ctrl, srv, detail) | self._marks.get((srv.source, srv.id), {})
        return Item(**fields | self._auto_marks(srv), action=lambda: self._on_pick(srv))

    def _auto_marks(self, srv: Server) -> dict:
        """Выбор сервера автогруппы: текущий отмечен; у сервера другой автогруппы — плашка о слиянии."""
        store, g = self._win.ctrl.store, self._quick
        if not g:
            return {}
        if store.catalog.resolve(g) is srv:
            return {"checked": True}
        other = store.auto_group(srv)
        if not (self._merge and other):
            return {}
        return {"warn": T.target.merge.format(server=split_flag(srv.name)[1] or srv.name, port=other.port,
                                              current=g.port)}

    # --- обработчики ---

    def _on_pick(self, server: Server) -> None:
        self.close()
        if self._pick:
            self._pick(server)

    def _on_fold(self, sub_id: str) -> None:
        """Свернуть или развернуть подписку: высота панели — по новому списку."""
        self._folded ^= {sub_id}
        self._g.server_height = self._list.refresh()

    def _on_wide(self) -> None:
        """«Все серверы»: вместо быстрых — серверы по подпискам."""
        self._wide = True
        self._g.server_height = self._list.refresh()
