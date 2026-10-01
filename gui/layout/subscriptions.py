"""Экран «Подписки»: поиск, карточка на каждую подписку, строки серверов, чипы портов в заголовке карточки."""
from __future__ import annotations

from app.store import MANUAL
from gui.kit.elements import (D, U, Badge, Button, Call, Card, Col, Each, Entry, Fmt, Header, If, Item, Line, Menu,
                              Row, Scroll, Sep, Text, View)
from gui.owners.subscriptions import SubscriptionsView, SubsUi
from . import styles as s
from .events import App, Port
from .parts import Ping, Status
from .ports import binding_menu
from .states import LinksForm, SubForm

server_menu = Menu()[
    Item(Fmt("Подключить на порт {target_port}"), when=D.target_port,
         callback=Call(SubscriptionsView.on_connect, D.sub_id, D.id)),
    Item("Открыть на новом порту", callback=Call(SubscriptionsView.on_add_port, D.sub_id, D.id)),
    Item("Проверить пинг", callback=SubscriptionsView.on_ping),
    Item("Копировать ссылку", when=~D.is_json, callback=App.copy(D.raw)),
    Sep(when=D.sub_id == MANUAL),
    Item("Удалить", when=D.sub_id == MANUAL, callback=SubscriptionsView.on_delete_server),
]

group_menu = Menu()[
    Item("Обновить", callback=SubscriptionsView.on_refresh),
    Item("Изменить…", callback=SubForm.edit),
    Item("Копировать ссылку подписки", callback=App.copy(D.url)),
    Sep(),
    Item("Удалить подписку", callback=SubscriptionsView.on_delete),
]

manual_menu = Menu()[
    Item("Добавить ссылки…", callback=LinksForm.add),
]

# Порт в заголовке карточки. Выбранный чип (U.target, по умолчанию первый) — цель, куда уходит клик по серверу.
_chip = Row(callback={"click": SubscriptionsView.on_select_target, "dblclick": Port.toggle, "menu": binding_menu},
            style=If(D.selected, s.chip_selected, s.chip))[
    Status(D.tone, style=s.small),
    Text(D.port, style=s.chip_port),
]

_group_head = Row(style=s.group_head)[
    Text(If(D.collapsed, "▸", "▾"), callback=SubscriptionsView.on_collapse, style=s.arrow),
    Text(If(D.busy, Fmt("{title}  · обновление…"), D.title), callback=SubscriptionsView.on_collapse,
         style=s.group_title),
    Text(If(U.query, Fmt("{shown} из {total}"), D.total), callback=SubscriptionsView.on_collapse, style=s.count),
    Row(style=s.chips)[
        Each(D.chips, key="id")[_chip],
    ],
    Button("+ порт", callback=Call(SubscriptionsView.on_add_port, D.id)),
    Button("⚡", callback=SubscriptionsView.on_ping_group, style=s.tool),
    Button("↻", when=D.id != MANUAL, callback=SubscriptionsView.on_refresh, style=s.tool),
    Button("⋯", callback=If(D.id == MANUAL, manual_menu, group_menu), style=s.tool),
]

_server_row = Row(callback={"click": Call(SubscriptionsView.on_connect, D.sub_id, D.id), "menu": server_menu},
                  style=If(D.active, s.row_active, s.row))[
    Col(style=If(D.active, s.stripe_active, s.stripe)),
    Badge(D.cc, style=s.cc),
    Col(style=s.server_name)[
        Text(D.name),
        Text(D.label, style=s.note),
    ],
    Text(D.ports, style=s.port_list),
    Ping(D.ping, style=s.ping_col),
]

_group = Card()[
    _group_head,
    Col(when=~D.collapsed)[
        Text(If(U.query, "Ничего не найдено", "Нет серверов — обновите подписку"), when=D.shown == 0, style=s.hint),
        Each(D.servers, key="id")[
            _server_row,
            Line(style=s.divider),
        ],
    ],
]

view = View(owner=SubscriptionsView, getter=SubscriptionsView.get_groups, ui=SubsUi, subscribe=[SubForm, LinksForm],
            style=s.page)[
    Header("Подписки")[
        Button("+ Подписка", callback=SubForm.new, style=s.accent),
        Button("+ Ссылки", callback=LinksForm.add),
        Button("↻ Обновить", callback=SubscriptionsView.on_refresh_all),
        Button("⚡ Пинг", callback=SubscriptionsView.on_ping_all),
    ],
    Entry(U.query, placeholder="Поиск по серверам", delay=250),
    Scroll(style=s.groups)[
        Text("Подписок нет. Нажмите «+ Подписка» или «+ Ссылки».", when=~D.groups, style=s.hint),
        Each(D.groups, key="id")[_group],
    ],
]
