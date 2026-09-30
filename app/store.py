"""Состояние приложения: подписки, серверы, группы, порты, правила маршрутизации, настройки. Хранится в JSON."""
from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import asdict, fields, replace
from pathlib import Path

from common.parser.models import Server
from .models import Binding, Group, Member, Rule, Settings, Subscription

MANUAL = "manual"
MANUAL_NAME = "Добавленные вручную"


def _app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "XrayHub"


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _app_dir() / "state.json"
        self.settings = Settings()
        self.subscriptions: list[Subscription] = []
        self.servers: dict[str, list[Server]] = {MANUAL: []}
        self.groups: list[Group] = []
        self.bindings: list[Binding] = []
        self.rules: list[Rule] = []        # порядок значим: первое совпадение
        self.collapsed: set[str] = set()   # id свёрнутых секций: подписок и групп
        self.selected = ""                 # id выбранной группы: клик по серверу выбирает его в ней
        self._save_lock = threading.Lock()

    def load(self) -> None:
        if not self.path.exists():
            return
        d = json.loads(self.path.read_text("utf-8"))
        known = {f.name for f in fields(Settings)}
        self.settings = Settings(**{k: v for k, v in d.get("settings", {}).items() if k in known})
        self.subscriptions = [Subscription(**s) for s in d.get("subscriptions", [])]
        self.servers = {k: [Server.from_dict(s) for s in v] for k, v in d.get("servers", {}).items()}
        self.servers.setdefault(MANUAL, [])
        self.groups = [Group(**(g | {"members": [Member(**m) for m in g.get("members", [])]}))
                       for g in d.get("groups", [])]
        self.bindings = [self._binding(b) for b in d.get("bindings", [])]
        self.rules = [Rule(**r) for r in d.get("rules", [])]
        self.collapsed = set(d.get("collapsed", []))
        self.selected = d.get("selected", "")

    def save(self) -> None:
        """Вызывается из GUI и из фоновых загрузок подписок. Запись под блокировкой: общий .tmp без неё
        подменялся бы посреди чужой записи. Коллекции сначала копируются целиком (list/dict/sorted — одна
        операция под GIL): обход живого dict или set, который меняет другой поток, падает."""
        with self._save_lock:
            data = {
                "settings": asdict(self.settings),
                "subscriptions": [asdict(s) for s in list(self.subscriptions)],
                "servers": {k: [s.to_dict() for s in v] for k, v in list(self.servers.items())},
                "groups": [asdict(g) for g in list(self.groups)],
                "bindings": [asdict(b) for b in list(self.bindings)],
                "rules": [asdict(r) for r in list(self.rules)],
                "collapsed": sorted(self.collapsed),
                "selected": self.selected,
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
            tmp.replace(self.path)

    def _binding(self, d: dict) -> Binding:
        """Привязка из состояния; прежняя «порт → сервер подписки» становится группой из этой подписки."""
        if "sub_id" not in d:
            return Binding(**d)
        sub = self.subscription(d["sub_id"])
        g = Group(self.unique_name(sub.name if sub else MANUAL_NAME), [Member(d["sub_id"])],
                  d.get("server_id", ""), d.get("server_name", ""))
        self.groups.append(g)
        return Binding(d["port"], g.id, d.get("enabled", False), d["id"])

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

    def groups_of(self, sub_id: str) -> list[Group]:
        """Группы, в которых есть серверы подписки."""
        return [g for g in self.groups if any(m.sub_id == sub_id for m in g.members)]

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

    def bindings_of(self, group_id: str) -> list[Binding]:
        return sorted((b for b in self.bindings if b.group_id == group_id), key=lambda b: b.port)

    def binding(self, binding_id: str) -> Binding | None:
        return next((b for b in self.bindings if b.id == binding_id), None)

    def rule(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    def next_port(self) -> int:
        used = {b.port for b in self.bindings}
        p = self.settings.first_port
        while p in used:
            p += 1
        return p

    def set_servers(self, sub_id: str, servers: list[Server]) -> None:
        for s in servers:
            s.source = sub_id
        self.servers[sub_id] = servers

    def remove_subscription(self, sub_id: str) -> None:
        """Серверы подписки уходят из групп; опустевшие группы удаляются вместе с портами."""
        self.subscriptions = [s for s in self.subscriptions if s.id != sub_id]
        self.servers.pop(sub_id, None)
        self.collapsed.discard(sub_id)
        for g in self.groups:
            if any(m.sub_id == sub_id for m in g.members):
                g.members = [m for m in g.members if m.sub_id != sub_id]
                if not g.members:
                    self.remove_group(g.id)

    def remove_group(self, group_id: str) -> None:
        self.groups = [g for g in self.groups if g.id != group_id]
        self.bindings = [b for b in self.bindings if b.group_id != group_id]
        self.collapsed.discard(group_id)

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
