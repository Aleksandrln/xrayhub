"""Модальные диалоги, открываются callback=State из states.py. ui — черновик: new_draft владельца строит его
из элемента, с которого диалог открыт, поля пишут в него. callback диалога проверяет черновик и отдаёт результат
подписчику группы (gui/owners/dialogs.py); возвращённый текст — ошибка в Actions."""
from __future__ import annotations

from gui.kit.elements import (FILL, D, U, Actions, Button, Col, Dialog, Each, Entry, Field, If, Row, Text, TextBox,
                              Title, Toggle)
from gui.owners.dialogs import GroupDialog, LinksDialog, PortDialog, SubscriptionDialog
from . import styles as s
from .states import GroupForm, LinksForm, PortForm, SubForm

# Добавление и редактирование подписки.
subscription = Dialog(state=SubForm, owner=SubscriptionDialog, width=460, ui=SubscriptionDialog.new_draft,
                      callback=SubscriptionDialog.on_ok)[
    Title(If(SubForm.new, "Новая подписка", "Подписка")),
    Field("Ссылка на подписку", hint="https://… или happ://add/https://… из панели (Remnawave, Marzban и т.п.)")[
        Entry(U.url, focus=True),
    ],
    Field("Название", hint="Пусто — возьмётся домен")[
        Entry(U.name),
    ],
    Field("User-Agent", hint="От него зависит формат ответа панели. Happ/… — обычно xray-JSON "
                             "с Auto-балансировщиками; v2rayN/… — список ссылок.")[
        Entry(U.user_agent),
    ],
    Field("HWID (необязательно)",
          hint="Нужен, если в панели включён лимит устройств. Отправляется в заголовке x-hwid.")[
        Entry(U.hwid),
    ],
    Button("Сгенерировать HWID", callback=SubscriptionDialog.on_generate_hwid, style=s.start),
    Actions(If(SubForm.new, "Добавить", "Сохранить")),
]

# Ссылки vless://, vmess://, ss://, trojan:// или xray-JSON; начальный текст —
# ссылки из буфера обмена. Enter — перевод строки.
links = Dialog(state=LinksForm, owner=LinksDialog, width=560, enter="none", ui=LinksDialog.new_draft,
               callback=LinksDialog.on_ok)[
    Title("Добавить серверы"),
    Field("Ссылки (по одной на строку), base64 подписки, xray-JSON или URL подписок")[
        TextBox(U.text, focus=True, style=s.links_box),
    ],
    Actions("Добавить"),
]

# Смена локального порта; ошибку занятого порта возвращает подписчик PortForm.
port = Dialog(state=PortForm, owner=PortDialog, width=300, ui=PortDialog.new_draft, callback=PortDialog.on_ok)[
    Title("Порт"),
    Field("Локальный порт (SOCKS5 + HTTP)")[
        Entry(U.port, focus=True, select=True),
    ],
    Actions("Применить"),
]

# Имя группы и подписки, входящие в неё целиком.
group = Dialog(state=GroupForm, owner=GroupDialog, width=420, ui=GroupDialog.new_draft, getter=GroupDialog.get_subs,
               callback=GroupDialog.on_ok)[
    Title("Группа"),
    Field("Название")[
        Entry(U.name, focus=True),
    ],
    Field("Подписки целиком", hint="Отдельные серверы добавляются из меню сервера на странице «Подписки» "
                                   "(«Добавить в группу»).")[
        Col()[
            Each(D.subs, key="id")[
                Row(style=s.line)[
                    Toggle(D.on, callback=GroupDialog.on_sub_toggle),
                    Text(D.title, style=FILL),
                ],
            ],
        ],
    ],
    Actions("Сохранить"),
]
