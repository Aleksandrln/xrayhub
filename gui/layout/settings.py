"""Страница «Настройки». ui — черновик из store.settings (SettingsPage.new_draft), поля пишут в него, on_save
его сохраняет."""
from __future__ import annotations

from gui.kit.elements import FILL, U, Button, Combo, Entry, Field, Form, Header, Row, Toggle, View
from gui.owners.settings import SettingsPage
from . import styles as s


page = View(owner=SettingsPage, ui=SettingsPage.new_draft, style=s.page)[
    Header("Настройки"),
    Form(style=s.form)[
        Field("Путь к xray.exe", hint="Рядом должны лежать geoip.dat и geosite.dat (есть в архиве Xray-core)")[
            Row(style=s.line)[
                Entry(U.xray_path, style=s.small | FILL),
                Button("Обзор…", callback=SettingsPage.on_browse),
            ],
        ],
        Field("Доступ из локальной сети",
              hint="Порты слушают 0.0.0.0 — к ним смогут подключаться другие устройства в сети", style=s.narrow)[
            Toggle(U.listen_lan),
        ],
        Field("Первый порт", hint="С него начинается нумерация новых портов", style=s.narrow)[
            Entry(U.first_port, style=s.port_entry),
        ],
        Field("URL проверки задержки", hint="Используется для пинга и для Auto-балансировщиков (leastPing)")[
            Entry(U.probe_url, style=s.small),
        ],
        Field("Уровень лога ядра", style=s.narrow)[
            Combo(U.loglevel, options=["debug", "info", "warning", "error", "none"], style=s.level_combo),
        ],
        Field("Закрывать в трей",
              hint="Крестик прячет окно, порты продолжают работать. Выход — из меню значка в трее", style=s.narrow)[
            Toggle(U.close_to_tray),
        ],
    ],
    Button("Сохранить", callback=SettingsPage.on_save, style=s.accent | s.end),
]
