"""Экран «Подписки»: поиск, секция на каждую подписку, строки серверов, чипы групп в заголовке секции."""
from __future__ import annotations

from app.store import MANUAL
from gui.kit.elements import (D, U, Badge, Button, Call, Card, Col, Each, Entry, Fmt, Header, If, Item, Line, Menu,
                              Row, Scroll, Sep, Text, View)
from gui.owners.subscriptions import SubscriptionsView, SubsUi
from . import styles as s
from .events import App, Group
from .groups import group_menu
from .parts import Ping, Status
from .states import LinksForm, SubForm

server_menu = Menu()[
    Item(Fmt("Выбрать в группе «{target}»"), when=D.target, callback=SubscriptionsView.on_connect),
    Item("Открыть в новой группе", callback=SubscriptionsView.on_open),
    Item("Добавить в группу", when=D.others)[
        Each(D.others, key="id")[
            Item(D.name, callback=Call(SubscriptionsView.on_add_to, D.id)),
        ],
    ],
    Item(Fmt("Убрать из группы «{target}»"), when=D.single, callback=SubscriptionsView.on_remove_from),
    Item("Проверить пинг", callback=SubscriptionsView.on_ping),
    Item("Копировать ссылку", when=~D.is_json, callback=App.copy(D.raw)),
    Sep(when=D.sub_id == MANUAL),
    Item("Удалить", when=D.sub_id == MANUAL, callback=SubscriptionsView.on_delete_server),
]

section_menu = Menu()[
    Item("Обновить", callback=SubscriptionsView.on_refresh),
    Item("Изменить…", callback=SubForm.edit),
    Item("Копировать ссылку подписки", callback=App.copy(D.url)),
    Sep(),
    Item("Удалить подписку", callback=SubscriptionsView.on_delete),
]

manual_menu = Menu()[
    Item("Добавить ссылки…", callback=LinksForm.add),
]

# Группа, в которую входит подписка. Выбранный чип — выбранная группа: в ней клик по серверу делает его рабочим.
_chip = Row(callback={"click": Group.select, "dblclick": Group.toggle, "menu": group_menu},
            style=If(D.selected, s.chip_selected, s.chip))[
    Status(D.tone, style=s.small),
    Text(D.name, style=s.chip_name),
]

_section_head = Row(style=s.section_head)[
    Text(If(D.collapsed, "▸", "▾"), callback=SubscriptionsView.on_collapse, style=s.arrow),
    Text(If(D.busy, Fmt("{title}  · обновление…"), D.title), callback=SubscriptionsView.on_collapse,
         style=s.section_title),
    Text(If(U.query, Fmt("{shown} из {total}"), D.total), callback=SubscriptionsView.on_collapse, style=s.count),
    Row(style=s.chips)[
        Each(D.chips, key="id")[_chip],
    ],
    Button("+ группа", hint="Новая группа из всей подписки с портом", callback=SubscriptionsView.on_new_group),
    Button(icon="ping", hint="Пинг серверов подписки", callback=SubscriptionsView.on_ping_section, style=s.tool),
    Button(icon="refresh", hint="Обновить подписку", when=D.id != MANUAL, callback=SubscriptionsView.on_refresh,
           style=s.tool),
    Button(icon="more", hint="Ещё", callback=If(D.id == MANUAL, manual_menu, section_menu), style=s.tool),
]

_server_row = Row(callback={"click": SubscriptionsView.on_connect, "menu": server_menu},
                  style=If(D.active, s.row_active, s.row))[
    Col(style=If(D.active, s.stripe_active, s.stripe)),
    Badge(If(D.cc, D.cc, "•"), style=s.cc),
    Col(style=s.server_name)[
        Text(D.name),
        Text(D.label, style=s.note),
    ],
    Text(D.ports, style=s.port_list),
    Ping(D.ping, style=s.ping_col),
    Button(icon="open", hint="Открыть в новой группе", callback=SubscriptionsView.on_open, style=s.tool),
]

_sub_block = Card()[
    _section_head,
    Col(when=~D.collapsed)[
        Text(If(U.query, "Ничего не найдено", "Нет серверов — обновите подписку"), when=D.shown == 0, style=s.hint),
        Each(D.servers, key="id")[
            _server_row,
            Line(style=s.divider),
        ],
    ],
]

view = View(owner=SubscriptionsView, getter=SubscriptionsView.get_sections, ui=SubsUi, subscribe=[SubForm, LinksForm],
            style=s.page)[
    Header("Подписки")[
        Button("+ Подписка", callback=SubForm.new, style=s.accent),
        Button("+ Ссылки", callback=LinksForm.add),
        Button("Обновить", icon="refresh", callback=SubscriptionsView.on_refresh_all),
        Button("Пинг", icon="ping", callback=SubscriptionsView.on_ping_all),
    ],
    Entry(U.query, placeholder="Поиск по серверам", delay=250),
    Scroll(style=s.sections)[
        Text("Подписок нет. Нажмите «+ Подписка» или «+ Ссылки».", when=~D.sections, style=s.hint),
        Each(D.sections, key="id")[_sub_block],
    ],
]
