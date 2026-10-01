"""Страница «Лог»: вывод ядра и сообщения приложения. Строки добавляет владелец через id="lines"."""
from __future__ import annotations

from gui.kit.elements import Button, Header, TextBox, View
from gui.owners.log import LogPage
from . import styles as s

page = View(owner=LogPage, style=s.page)[
    Header("Лог")[
        Button("Очистить", callback=LogPage.on_clear),
    ],
    TextBox(id="lines", readonly=True, style=s.log_text),
]
