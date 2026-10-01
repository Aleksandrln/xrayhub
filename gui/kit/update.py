"""Updater: связывает View с владельцем. Данные — getter владельца, нажатия — его методы; после колбэка
getter вызывается заново, и Renderer применяет разницу. Устройство — gui/layout/RENDERER.md."""
from __future__ import annotations

from .elements import Call, View
from .render import Renderer, resolve


class Updater:
    """`Updater(root, page, Owner()).widget.pack()`; owner — экземпляр класса из View(owner=…)."""

    def __init__(self, master, view: View, owner: object) -> None:
        if not isinstance(owner, cls := view.config["owner"]):
            raise TypeError(f"владелец View — {cls.__name__}, передан {type(owner).__name__}")
        self._view, self._owner, self._data = view, owner, None
        self._root = Renderer(self._on_callback).build(view, master)
        self.widget = self._root.widget
        self._refresh()

    def _refresh(self) -> None:
        self._data = self._view.getter(self._owner) if self._view.getter else None
        self._root.refresh(self._data)

    def _on_callback(self, cb: object) -> None:
        """Аргументы Call — по данным, которые сейчас на экране."""
        method, args = (cb.method, cb.args) if isinstance(cb, Call) else (cb, ())
        method(self._owner, *(resolve(a, self._data) for a in args))
        self._refresh()
