"""Диалог «Объединить автогруппы»: какую оставить и сводка по выбору."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import slint

from app.state.models import Group
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.theme import ping_text, plural, split_flag
from gui.present import group_status, group_title, rule_title

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .layer import Dialogs


class MergeDialog:
    def __init__(self, win: MainWindow, layer: Dialogs) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._layer = layer
        self._pair: tuple[Group, Group] | None = None  # цель, источник
        win.bind(self._g, merge_picked=self._on_picked)

    def open(self, target: Group, source: Group, on_merge: Callable[[Group, Group], None]) -> None:
        """По умолчанию остаётся target; on_merge(оставшаяся, удаляемая)."""
        self._pair = (target, source)
        self._g.merge_options = slint.ListModel([self._option(g) for g in self._pair])
        self._on_picked(0)
        self._layer.open("merge", T.merge_dialog.title, T.merge_dialog.ok, lambda: self._on_ok(on_merge))

    def _option(self, g: Group) -> dict:
        ctrl = self._win.ctrl
        srv = ctrl.store.catalog.resolve(g)
        cc, name = split_flag(srv.name if srv else g.name)
        ping = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)[0]
        detail = " · ".join(x for x in (f":{g.port}", group_status(ctrl, g)[0], ping) if x)
        return {"name": name or g.name, "detail": detail, "flag": flag(cc), "has_flag": bool(cc)}

    # --- обработчики ---

    def _on_picked(self, index: int) -> None:
        """Сводка: приложения удаляемой → оставшаяся, приложения оставшейся остаются, порт удаляемой свободен."""
        if not self._pair or index not in (0, 1):
            return
        store, g = self._win.ctrl.store, self._g
        keep, gone = self._pair[index], self._pair[1 - index]
        stay = [rule_title(r) for r in store.rules.of(keep)]
        g.merge_pick = index
        g.merge_move = T.merge_dialog.move.format(apps=", ".join(rule_title(r) for r in store.rules.of(gone)),
                                                  target=group_title(keep))
        g.merge_stay = plural(len(stay), T.merge_dialog.stay_one, T.merge_dialog.stay,
                              T.merge_dialog.stay).format(apps=", ".join(stay))
        g.merge_port = T.merge_dialog.port.format(port=gone.port)

    def _on_ok(self, on_merge: Callable[[Group, Group], None]) -> None:
        if self._pair:
            keep, gone = self._pair[self._g.merge_pick], self._pair[1 - self._g.merge_pick]
            self._layer.close()
            on_merge(keep, gone)
