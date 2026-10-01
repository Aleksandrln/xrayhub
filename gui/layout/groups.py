"""Панель «Группы»: большая кнопка питания, рамка на каждую группу (порты, карточки участников), строки
маршрутизации и ядра."""
from __future__ import annotations

from gui.kit.elements import (FILL, D, Badge, Box, Button, Call, Card, Col, Each, Fmt, Header, If, Item, Menu, Power,
                              Row, Scroll, Sep, Text, Toggle, View)
from gui.owners.groups import GroupsPanel
from . import styles as s
from .events import App, Group
from .parts import Ping, Status
from .states import GroupForm, PortForm

_CAPTIONS = {"on": "ПОДКЛЮЧЁН", "wait": "ЗАПУСК…", "error": "ОШИБКА", "off": "ОТКЛЮЧЁН"}

# Меню группы: у рамки и у чипа группы в «Подписках», поэтому на событиях.
group_menu = Menu()[
    Item("Изменить…", callback=GroupForm.edit),
    Item("Добавить порт", callback=Group.add_port),
    Item(If(D.enabled, "Выключить порты", "Включить порты"), callback=Group.toggle),
    Sep(),
    Item("Удалить группу", callback=Group.remove),
]

_port_menu = Menu()[
    Item(If(D.enabled, "Выключить", "Включить"), callback=GroupsPanel.on_port_toggle),
    Item("Изменить порт…", callback=PortForm.change),
    Item("Перенести в группу", when=D.others)[
        Each(D.others, key="id")[
            Item(D.name, callback=Call(GroupsPanel.on_move, D.id)),
        ],
    ],
    Item(Fmt("Копировать {socks}"), callback=App.copy(D.socks)),
    Item(Fmt("Копировать {http}"), callback=App.copy(D.http)),
    Sep(),
    Item("Отвязать", callback=GroupsPanel.on_unbind),
]

_port_line = Row(style=s.line)[
    Status(D.tone),
    Text(Fmt("{listen}:{port}"), style=s.port_title),
    Button(icon="copy", hint="Скопировать адрес SOCKS5", callback=App.copy(D.socks), style=s.tool),
    Text(style=FILL),
    Button("Отвязать", callback=GroupsPanel.on_unbind, style=s.tool),
    Button(icon="more", hint="Порт", callback=_port_menu, style=s.tool),
]

# Подписка целиком: имя подписки, ниже её сервер. Один сервер: имя сервера, ниже подписка.
_member = Card(style=s.member)[
    Row(style=s.line)[
        Power(diameter=38, hint="Сделать рабочим в группе или выключить порты группы",
              callback=GroupsPanel.on_member_power, style=s.member_power),
        Col(style=FILL)[
            Row(style=s.line)[
                Badge(D.cc, when=D.single, style=s.cc_small),
                Text(D.title, style=s.member_title),
                Text(Fmt("↑ {up}  ↓ {down}"), when=D.up, style=s.note),
                Ping(D.ping, style=s.small),
            ],
            Row(style=s.line)[
                Badge(D.cc, when=~D.single & D.found, style=s.cc_small),
                Text(If(D.found | D.single, D.detail, "нет серверов"), style=If(D.single | ~D.found, s.muted, s.small)),
                Text(If(D.working, D.status, "резерв"), style=If(D.working, s.status_alert, s.status)),
            ],
        ],
    ],
    Button("Пинг", icon="ping", callback=GroupsPanel.on_member_ping),
]

# Клик по рамке выбирает группу: клик по серверу в «Подписках» делает его рабочим в ней.
_group_box = Box(D.name, callback={"click": Group.select, "menu": group_menu},
             style=If(D.selected, s.box_selected, s.box))[
    Row(style=s.line)[
        Text("Нет портов", when=~D.ports, style=s.note | FILL),
        Col(when=D.ports, style=FILL)[
            Each(D.ports, key="id")[_port_line],
        ],
        Button("+ Порт", callback=Group.add_port, style=s.start),
    ],
    Text(Fmt("{missing}  (нет в группе)"), when=D.missing, style=s.error),
    Each(D.members, key="key")[_member],
    Text("Нет серверов — выберите группу и кликните сервер на странице «Подписки».", when=~D.members, style=s.hint),
]

panel = View(owner=GroupsPanel, getter=GroupsPanel.get_groups, subscribe=[Group, GroupForm, PortForm],
             style=s.panel)[
    Header("Группы", style=s.panel_head),
    Power((D.power.func(_CAPTIONS.get), D.timer), diameter=140, big=True, hint="Включить или выключить все порты",
          callback=GroupsPanel.on_power_all, style=s.power_all),
    Button("+ Группа", callback=GroupsPanel.on_add, style=s.accent | s.start),
    Scroll(style=s.cards)[
        Text("Групп нет.\n\nГруппа — серверы из подписок, из которых работает один; к группе привязываются порты. "
             "Клик по группе выбирает её, клик по серверу в подписке делает его рабочим в выбранной группе.",
             when=~D.groups, style=s.hint),
        Each(D.groups, key="id")[_group_box],
    ],
    Row(style=s.status_row)[
        Status(D.tun_tone),
        Text(Fmt("Маршрутизация: {tun}"), style=s.core_text),
        Toggle(D.routing, callback=GroupsPanel.on_routing),
    ],
    Row(style=s.status_row)[
        Status(D.core_tone),
        Col(style=FILL)[
            Text(D.core, style=s.core_text),
            Text(D.core_detail, when=D.core_detail, style=s.note),
        ],
        Button(icon="refresh", hint="Перезапустить ядро", callback=GroupsPanel.on_restart_core, style=s.tool),
    ],
]
