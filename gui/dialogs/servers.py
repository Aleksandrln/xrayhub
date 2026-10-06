"""Панель серверов поверх меню или диалога: «Все серверы…», «Закрепить сервер», выбор сервера автогруппы и
свободного сервера группы."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.state.models import Group
from common.parser.models import Server
from gui.kit.menu import Fold, Item, ItemList, MenuItem
from gui.kit.texts import T
from gui.kit.theme import split_flag
from gui.present import rule_title, source_title
from .rows import server_entry

if TYPE_CHECKING:
    from gui.window import MainWindow


class ServerPanel:
    """Поиск, заголовок подписки (число серверов, свернуть), под ним её серверы с флагом и пингом."""

    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._list = ItemList(self._g, "server_")
        self._pick: Callable[[Server], None] | None = None
        self._folded: set[str] = set()                # свёрнутые подписки (до выхода из приложения)
        self._shut: set[str] = self._folded           # свёрнутые сейчас; в выборе сервера группы — своё
        self._marks: dict[tuple[str, str], dict] = {}  # (подписка, id сервера) → поля его пункта
        self._group: Group | None = None              # выбор сервера этой группы: автогруппы или свободного
        self._merge = False                           # плашка о слиянии с автогруппой сервера
        win.bind(self._g, server_picked=self._list.on_pick, server_searched=self._list.on_search)

    def open(self, marks: dict[tuple[str, str], dict], on_pick: Callable[[Server], None],
             group: Group | None = None, merge: bool = False) -> None:
        """marks — поля пунктов отдельных серверов (Item); group — выбор сервера этой группы: текущий отмечен и
        первый в своей подписке, остальные подписки свёрнуты. Высота панели — по списку без поиска."""
        self._marks, self._pick = marks, on_pick
        self._group, self._merge = group, merge
        self._shut = self._folded
        if group:
            cur = self._current()
            self._shut = set(self._win.ctrl.store.catalog.sources()) - {cur.source} if cur else set(self._folded)
        if height := self._list.show(self._items):
            self._g.server_height = height
            self._g.server_panel = True

    def close(self) -> None:
        self._g.server_panel = False

    def _items(self, query: str) -> list[MenuItem]:
        """Пункты по поиску (имя, код страны, подписка). При поиске подписки развёрнуты: свёрнутая спрятала бы
        найденное; в выборе сервера группы — без заголовков."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        q = query.strip().lower()
        cur = self._current()
        items: list[MenuItem] = []
        for sid in store.catalog.sources():
            servers = store.catalog.servers.get(sid, [])
            whole = q in source_title(ctrl, sid).lower()
            found = [s for s in servers if whole or q in s.name.lower() or q == split_flag(s.name)[0].lower()]
            if not found:
                continue
            folded = not q and sid in self._shut
            if not (self._group and q):
                items.append(Fold(source_title(ctrl, sid), lambda sid=sid: self._on_fold(sid),
                                  f"{len(found)} / {len(servers)}" if q else str(len(servers)), folded, bool(q)))
            if not folded:
                found.sort(key=lambda s: s is not cur)
                items += [self._server(srv) for srv in found]
        return items

    def _current(self) -> Server | None:
        """Текущий сервер в выборе: у автогруппы — её сервер, у обычной группы — свободный."""
        g, catalog = self._group, self._win.ctrl.store.catalog
        if not g:
            return None
        if g.auto:
            return catalog.resolve(g)
        return catalog.locate(g).get(g.free.server_id) if g.free else None

    def _server(self, srv: Server) -> Item:
        fields = server_entry(self._win.ctrl, srv) | self._marks.get((srv.source, srv.id), {})
        return Item(**fields | self._auto_marks(srv), action=lambda: self._on_pick(srv))

    def _auto_marks(self, srv: Server) -> dict:
        """Выбор сервера группы: текущий отмечен. Выбор сервера автогруппы: сервер другой автогруппы подписан её
        портом и приложениями, merge — плашка о слиянии."""
        store, g = self._win.ctrl.store, self._group
        if not g:
            return {}
        if self._current() is srv:
            return {"checked": True}
        if not g.auto or not (other := store.auto_group(srv)):
            return {}
        marks = {"detail": T.target.auto_detail.format(
            port=other.port, apps=", ".join(rule_title(r) for r in store.rules.of(other)))}
        if self._merge:
            marks["warn"] = T.target.merge.format(server=split_flag(srv.name)[1] or srv.name, port=other.port,
                                                  current=g.port)
        return marks

    # --- обработчики ---

    def _on_pick(self, server: Server) -> None:
        self.close()
        if self._pick:
            self._pick(server)

    def _on_fold(self, sub_id: str) -> None:
        """Свернуть или развернуть подписку (вне выбора сервера группы — запоминается): высота панели — по новому
        списку."""
        self._shut ^= {sub_id}
        self._g.server_height = self._list.refresh()
