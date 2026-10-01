"""Состояние приложения: подписки, серверы, группы, правила маршрутизации, настройки. Хранится в JSON."""
from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import asdict, fields, replace
from pathlib import Path

from common.parser.models import Server
from .models import Group, Member, Rule, Settings, Subscription, View

MANUAL = "manual"
MANUAL_NAME = "Добавленные вручную"
# Формат state.json. Миграций нет: из файла другой версии читаются только настройки.
_VERSION = 1


def _app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "XrayHub"


def _known[D](cls: type[D], d: dict) -> D:
    """Dataclass из словаря без незнакомых полей: новые поля получают значения по умолчанию, без новой версии."""
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in d.items() if k in names})


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _app_dir() / "state.json"
        self.settings = Settings()
        self.subscriptions: list[Subscription] = []
        self.servers: dict[str, list[Server]] = {MANUAL: []}
        self.groups: list[Group] = []
        self.rules: list[Rule] = []        # порядок значим: первое совпадение
        self.collapsed: set[str] = set()   # свёрнутые разделы списка: id подписки или «группировка:ключ»
        self.selected = ""                 # id выбранной группы: клик по серверу выбирает его в ней
        self.view = View()
        self.backup: Path | None = None    # куда сохранён файл другой версии формата
        self._save_lock = threading.Lock()

    def load(self) -> None:
        """Файл другой версии формата копируется в state.json.bak, из него берутся только настройки."""
        if not self.path.exists():
            return
        d = json.loads(self.path.read_text("utf-8"))
        self.settings = _known(Settings, d.get("settings", {}))
        if d.get("version") != _VERSION:
            self.backup = self.path.with_name(self.path.name + ".bak")
            self.backup.write_bytes(self.path.read_bytes())
            return
        self.subscriptions = [Subscription(**s) for s in d.get("subscriptions", [])]
        self.servers = {k: [Server.from_dict(s) for s in v] for k, v in d.get("servers", {}).items()}
        self.servers.setdefault(MANUAL, [])
        self.groups = [Group(**(g | {"members": [Member(**m) for m in g.get("members", [])]}))
                       for g in d.get("groups", [])]
        self.rules = [Rule(**r) for r in d.get("rules", [])]
        self.collapsed = set(d.get("collapsed", []))
        self.selected = d.get("selected", "")
        self.view = _known(View, d.get("view", {}))

    def save(self) -> None:
        """Вызывается из GUI и из фоновых загрузок подписок. Запись под блокировкой: общий .tmp без неё
        подменялся бы посреди чужой записи. Коллекции сначала копируются целиком (list/dict/sorted — одна
        операция под GIL): обход живого dict или set, который меняет другой поток, падает."""
        with self._save_lock:
            data = {
                "version": _VERSION,
                "settings": asdict(self.settings),
                "subscriptions": [asdict(s) for s in list(self.subscriptions)],
                "servers": {k: [s.to_dict() for s in v] for k, v in list(self.servers.items())},
                "groups": [asdict(g) for g in list(self.groups)],
                "rules": [asdict(r) for r in list(self.rules)],
                "collapsed": sorted(self.collapsed),
                "selected": self.selected,
                "view": asdict(self.view),
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
            tmp.replace(self.path)

    # --- выборки ---

    def sources(self) -> list[str]:
        """sub_id источников серверов в порядке отображения; MANUAL — в конце, если не пусто."""
        out = [s.id for s in self.subscriptions]
        if self.servers.get(MANUAL):
            out.append(MANUAL)
        return out

    def subscription(self, sub_id: str) -> Subscription | None:
        return next((s for s in self.subscriptions if s.id == sub_id), None)

    def group(self, group_id: str) -> Group | None:
        return next((g for g in self.groups if g.id == group_id), None)

    def selected_group(self) -> Group | None:
        """Выбранная группа; если её нет — первая."""
        return self.group(self.selected) or next(iter(self.groups), None)

    def sub_group(self, sub_id: str) -> Group | None:
        """Группа подписки (MANUAL — «Ручных»)."""
        return next((g for g in self.groups if g.sub_id == sub_id), None)

    def unique_name(self, name: str) -> str:
        names = {g.name for g in self.groups}
        base, i = name, 2
        while name in names:
            name, i = f"{base} ({i})", i + 1
        return name

    def _find(self, sub_id: str, server_id: str, server_name: str) -> Server | None:
        lst = self.servers.get(sub_id, [])
        return next((s for s in lst if s.id == server_id), None) \
            or next((s for s in lst if s.name == server_name), None)

    def _member_servers(self, m: Member) -> list[Server]:
        if not m.server_id:
            return list(self.servers.get(m.sub_id, []))
        found = self._find(m.sub_id, m.server_id, m.server_name)
        if found and found.id != m.server_id:
            m.server_id = found.id
        return [found] if found else []

    def servers_of(self, g: Group) -> list[Server]:
        """Серверы группы в порядке участников, без повторов."""
        out: dict[str, Server] = {}
        for m in g.members:
            for s in self._member_servers(m):
                out.setdefault(s.id, s)
        return list(out.values())

    def member(self, g: Group, server: Server) -> Member | None:
        """Участник группы, который добавил в неё именно этот сервер (не всю подписку)."""
        return next((m for m in g.members if m.server_id and m.sub_id == server.source
                     and any(s.id == server.id for s in self._member_servers(m))), None)

    def member_of(self, g: Group, server: Server) -> Member | None:
        """Участник, через которого сервер входит в группу."""
        return next((m for m in g.members if any(s.id == server.id for s in self._member_servers(m))), None)

    def pick(self, g: Group, m: Member) -> Server | None:
        """Сервер участника: выбранный в группе, иначе последний выбранный из него, иначе первый."""
        servers, chosen = self._member_servers(m), self.resolve(g)
        return next((s for s in servers if chosen and s.id == chosen.id), None) \
            or self._find(m.sub_id, m.last_id, m.last_name) or next(iter(servers), None)

    def select(self, g: Group, server: Server) -> None:
        """Сервер становится выбранным в группе; участник-подписка его запоминает."""
        g.server_id, g.server_name = server.id, server.name
        if (m := self.member_of(g, server)) and not m.server_id:
            m.last_id, m.last_name = server.id, server.name

    def resolve(self, g: Group) -> Server | None:
        """Выбранный сервер группы; None — не выбран или его больше нет в группе."""
        servers = self.servers_of(g)
        found = next((s for s in servers if s.id == g.server_id), None) \
            or next((s for s in servers if s.name == g.server_name), None)
        if found and found.id != g.server_id:
            g.server_id = found.id
        return found

    def rule(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    def set_servers(self, sub_id: str, servers: list[Server]) -> None:
        for s in servers:
            s.source = sub_id
        self.servers[sub_id] = servers

    def remove_subscription(self, sub_id: str) -> None:
        """Серверы подписки уходят из групп; опустевшие группы удаляются."""
        self.subscriptions = [s for s in self.subscriptions if s.id != sub_id]
        self.servers.pop(sub_id, None)
        self.collapsed.discard(sub_id)
        for g in self.groups:
            if g.sub_id == sub_id:
                g.sub_id = ""
            if any(m.sub_id == sub_id for m in g.members):
                g.members = [m for m in g.members if m.sub_id != sub_id]
                if not g.members:
                    self.remove_group(g.id)

    def remove_group(self, group_id: str) -> None:
        self.groups = [g for g in self.groups if g.id != group_id]
        self.collapsed.discard(f"group:{group_id}")
        self.view.expanded = [i for i in self.view.expanded if i != group_id]

    # --- правила ---

    def put_rule(self, rule: Rule) -> None:
        """Новое правило — в конец списка, существующее (тот же id) заменяется на месте."""
        i = next((i for i, r in enumerate(self.rules) if r.id == rule.id), None)
        if i is None:
            self.rules.append(rule)
        else:
            self.rules[i] = rule

    def duplicate_rule(self, rule_id: str) -> Rule | None:
        """Копия с новым id сразу после исходного; списки копируются, чтобы правка копии не меняла исходное."""
        r = self.rule(rule_id)
        if not r:
            return None
        copy = replace(r, id=Rule().id, processes=list(r.processes), domains=list(r.domains),
                       ip_cidr=list(r.ip_cidr), ports=list(r.ports))
        self.rules.insert(self.rules.index(r) + 1, copy)
        return copy

    def move_rule(self, rule_id: str, delta: int) -> bool:
        """Сдвинуть правило на delta позиций в пределах списка. False — ничего не изменилось."""
        r = self.rule(rule_id)
        if not r:
            return False
        i = self.rules.index(r)
        j = max(0, min(len(self.rules) - 1, i + delta))
        if i != j:
            self.rules.insert(j, self.rules.pop(i))
        return i != j

    def remove_rule(self, rule_id: str) -> None:
        self.rules = [r for r in self.rules if r.id != rule_id]
