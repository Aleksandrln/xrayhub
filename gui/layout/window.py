"""Главное окно: навигация, страницы, тост; значок в трее."""
from __future__ import annotations

from gui.kit.elements import FILL, D, U, Col, Fmt, Include, Item, Row, Sep, Switch, Tabs, Text, Toast, Tray, Window
from gui.owners.window import MainWindow, WindowUi
from . import groups, log, settings, subscriptions
from . import styles as s
from .events import App
from .parts import NavTab
from .states import Nav

main = Window("XrayHub", owner=MainWindow, size=(1180, 720), minsize=(900, 520), ui=WindowUi,
              start=MainWindow.on_start, poll=MainWindow.on_poll, callback=MainWindow.on_close, subscribe=[App],
              style=s.window)[
    Row(style=FILL)[
        Col(style=s.sidebar)[
            Text("XH", style=s.logo),
            Tabs(style=s.tabs)[
                NavTab("☰", "Подписки", callback=Nav.subs),
                NavTab("≣", "Лог", callback=Nav.log),
                NavTab("⚙", "Настройки", callback=Nav.settings),
            ],
        ],
        Switch(state=Nav, style=FILL)[
            Row(state=Nav.subs)[
                Include(subscriptions.view, style=FILL),
                Include(groups.panel, style=s.side_panel),
            ],
            Include(log.page, state=Nav.log),
            Include(settings.page, state=Nav.settings),
        ],
    ],
    Toast(U.toast, timeout=6000, style=s.toast),
]

tray = Tray(owner=MainWindow, getter=MainWindow.get_tray, callback=MainWindow.on_show, icon="xrayhub.ico",
            tooltip=Fmt("XrayHub — {status}", status=D.core_title))[
    Item("Открыть", callback=MainWindow.on_show),
    Item("Запустить все порты", callback=MainWindow.on_start_all),
    Item("Остановить все порты", callback=MainWindow.on_stop_all),
    Sep(),
    Item("Выход", callback=MainWindow.on_exit),
]
