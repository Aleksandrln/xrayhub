"""События для окна: (вид, *аргументы) в Controller.events, обработчик — MainWindow._on_<вид>."""
from __future__ import annotations

from enum import StrEnum


class Event(StrEnum):
    SUBS = "subs"          # список подписок
    SUB = "sub"            # (id подписки): её серверы
    BUSY = "busy"          # (id подписки, загружается ли)
    GROUPS = "groups"      # группы и их порты
    RULES = "rules"
    PING = "ping"          # (id сервера): пинг изменился
    FASTEST = "fastest"    # (id группы): «Выбрать самый быстрый» закончен
    DOWN = "down"          # (id сервера): рабочий сервер групп перестал отвечать
    STATS = "stats"        # (скорость портов, системная статистика xray)
    CORE = "core"          # состояние xray
    TUN = "tun"            # состояние роутера (sing-box) и маршрутизации
    CONNS = "conns"        # соединения роутера
    UPDATE = "update"      # (по расписанию ли): состояние обновления программы
    TRAY = "tray"          # (действие): пункт меню трея
    LOG = "log"            # (строка): страница «Лог»
    ERROR = "error"        # (текст): красный тост
    INFO = "info"          # (текст): зелёный тост
