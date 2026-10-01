"""Проверочный экран рендерера: `python -m gui.layout.demo`. Показывает то, что рендерер уже умеет
(gui/layout/RENDERER.md, «Порядок реализации»); стили — свои, экран не из приложения."""
from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace

from gui.kit import theme
from gui.kit.elements import FILL, D, Button, Call, Col, Fmt, Font, Pad, Row, Text, View
from gui.kit.theme import CARD, MUTED, PANEL
from gui.kit.update import Updater
from .styles import tone


class DemoOwner:
    def __init__(self) -> None:
        self._first = self._second = 0

    def get_counts(self) -> SimpleNamespace:
        return SimpleNamespace(first=self._first, second=self._second,
                               tone="ok" if self._first == self._second else "wait")

    def on_add_first(self) -> None:
        self._first += 1

    def on_copy_first(self, value: int) -> None:
        self._second = value

    def on_reset(self) -> None:
        self._first = self._second = 0


_page = {"p": Pad(18, (16, 18)), "gap": 10}
_heading = {"font": Font(13, bold=True)}
_block = FILL | {"bg": CARD, "p": Pad(12, 10), "gap": 6}
_note = {"font": Font(8), "color": MUTED}
_status_row = {"bg": PANEL, "align": "center", "p": Pad((12, 6), 4), "gap": 6}

page = View(owner=DemoOwner, getter=DemoOwner.get_counts, style=_page)[
    Text("Два блока", style=_heading),
    Row(style={"gap": 10})[
        Col(style=_block)[
            Text(Fmt("Первый блок: {first}")),
            Text("растёт по кнопке", style=_note),
            Button("+1", callback=DemoOwner.on_add_first, style={"kind": "accent", "self": "start"}),
        ],
        Col(style=_block)[
            Text(Fmt("Второй блок: {second}")),
            Text("берёт значение первого", style=_note),
            Button("Взять из первого", callback=Call(DemoOwner.on_copy_first, D.first), style={"self": "end"}),
        ],
    ],
    Row(style=_status_row)[
        Text("●", style={"color": tone(D.tone)}),
        Text(Fmt("{first} / {second}"), style=FILL | _note),
        Button("Сброс", icon="refresh", callback=DemoOwner.on_reset, style={"kind": "tool"}),
    ],
]


if __name__ == "__main__":
    root = tk.Tk()
    theme.setup(root)
    root.configure(bg=theme.BG)
    Updater(root, page, DemoOwner()).widget.pack(fill="both", expand=True)
    root.mainloop()
