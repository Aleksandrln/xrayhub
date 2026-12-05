"""Панель серверов — боковой список (gui/side.py) у меню, диалога или кнопки: «Все серверы…», «Выбрать VPN»,
выбор сервера и свободного сервера группы."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.state.models import Group
from common.parser.models import Server
from gui.kit.menu import Fold, Item, MenuItem
from common.texts import T
from gui.kit.theme import split_flag
from gui.present import lead_free, source_title
from .rows import server_entry

if TYPE_CHECKING:
    from gui.window import MainWindow


class ServerPanel:
    """Поиск, заголовок подписки (число серверов, свернуть), под ним её серверы с флагом и пингом."""

    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._pick: Callable[[Server], None] | None = None
        self._folded: set[str] = set()                # свёрнутые подписки (до выхода из приложения)
        self._shut: set[str] = self._folded           # свёрнутые сейчас; в выборе сервера группы — своё
        self._marks: dict[tuple[str, str], dict] = {}  # (подписка, id сервера) → поля его пункта
        self._group: Group | None = None              # выбор свободного сервера этой группы

    def open(self, marks: dict[tuple[str, str], dict], on_pick: Callable[[Server], None],
             group: Group | None = None) -> None:
        """marks — поля пунктов отдельных серверов (Item); group — выбор свободного сервера этой группы: текущий
        отмечен и первый в своей подписке, остальные подписки свёрнуты."""
        self._marks, self._pick, self._group = marks, on_pick, group
        self._shut = self._folded
        if group:
            cur = self._current()
            self._shut = set(self._win.ctrl.store.catalog.sources()) - {cur.source} if cur else set(self._folded)
        self._win.side.open(self._items, placeholder=T.target.server_search)

    def close(self) -> None:
        self._win.side.close()

    def _items(self, query: str) -> list[MenuItem]:
        """Пункты по поиску (имя, код страны, подписка). При поиске подписки развёрнуты: свёрнутая спрятала бы
        найденное; в выборе сервера группы — без заголовков."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        q = query.strip().lower()
        cur = self._current()
        items: list[MenuItem] = []
        for sid in store.catalog.sources():
            servers = store.catalog.servers_in(sid)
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
        """Текущий сервер в выборе: свободный строки выбора (lead_free)."""
        g = self._group
        ref = lead_free(g) if g else None
        return self._win.ctrl.store.catalog.found(g).get(ref.server_id) if ref else None

    def _server(self, srv: Server) -> Item:
        fields = server_entry(self._win.ctrl, srv) | self._marks.get((srv.source, srv.id), {})
        if self._group and self._current() is srv:
            fields["checked"] = True
        return Item(**fields, action=lambda: self._on_pick(srv))

    # --- обработчики ---

    def _on_pick(self, server: Server) -> None:
        if self._pick:
            self._pick(server)

    def _on_fold(self, sub_id: str) -> None:
        """Свернуть или развернуть подписку (вне выбора сервера группы — запоминается)."""
        self._shut ^= {sub_id}
