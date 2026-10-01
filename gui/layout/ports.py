"""Панель «Порты»: карточка на каждую привязку, строка состояния ядра."""
from __future__ import annotations

from gui.kit.elements import (FILL, D, Badge, Button, Card, Each, Fmt, Header, If, Item, Menu, Row, Scroll, Sep,
                              Text, Toggle, View)
from gui.owners.ports import PortsPanel
from . import styles as s
from .events import App, Port
from .parts import Ping, Status
from .states import PortForm

# Меню порта: у карточки и у чипа в заголовке подписки, поэтому на событиях.
binding_menu = Menu()[
    Item(If(D.enabled, "Выключить", "Включить"), callback=Port.toggle),
    Item("Изменить порт…", callback=PortForm.change),
    Item(Fmt("Копировать {socks}"), callback=App.copy(D.socks)),
    Item(Fmt("Копировать {http}"), callback=App.copy(D.http)),
    Sep(),
    Item("Удалить порт", callback=Port.remove),
]

_card = Card(callback={"menu": binding_menu}, style=s.card)[
    Row(style=s.line)[
        Status(D.tone),
        Text(Fmt("{listen}:{port}"), style=s.port_title),
        Toggle(D.enabled, disabled=~D.server_id, callback=PortsPanel.on_port_toggle),
    ],
    Row(style=s.line)[
        Badge(D.cc, when=D.cc, style=s.cc_small),
        Text(If(D.name, D.name, "сервер не выбран"), style=If(D.missing, s.error, s.small)),
        Text("  (нет в подписке)", when=D.missing & D.name, style=s.error),
    ],
    Text(D.group, style=s.note),
    Row(style=s.line)[
        Text(D.status, style=If(D.tone.in_(("wait", "error")), s.status_alert, s.status)),
        Text(Fmt("   ↑ {up}   ↓ {down}"), when=D.up, style=s.note),
    ],
    Row(style=s.tools)[
        Button("Копировать", callback=App.copy(D.socks), style=s.tool),
        Button("Пинг", callback=PortsPanel.on_ping, style=s.tool),
        Ping(D.ping, style=s.small | FILL),
        Button("Порт…", callback=PortForm.change, style=s.tool),
        Button("✕", callback=PortsPanel.on_port_remove, style=s.tool),
    ],
]

panel = View(owner=PortsPanel, getter=PortsPanel.get_ports, subscribe=[Port, PortForm],
             style=s.panel)[
    Header("Порты", style=s.panel_head)[
        Button("Старт все", callback=PortsPanel.on_start_all),
        Button("Стоп все", callback=PortsPanel.on_stop_all),
    ],
    Scroll(style=s.cards)[
        Text("Нет портов.\n\nКлик по серверу в подписке — поднять порт с этим сервером. «+ порт» в заголовке "
             "подписки — ещё один порт на ту же подписку.", when=~D.bindings, style=s.hint),
        Each(D.bindings, key="id")[_card],
    ],
    Row(style=s.core_row)[
        Status(D.core_tone),
        Text(D.core, style=s.core_text),
        Button("⟳", callback=PortsPanel.on_restart_core, style=s.tool),
    ],
]
