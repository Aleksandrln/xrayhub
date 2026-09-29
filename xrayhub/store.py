"""Состояние приложения: подписки, серверы, привязки портов, настройки. Хранится в JSON."""
from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .engine.xrayconf import DEFAULT_PROBE_URL
from .servers.links import Server
from .servers.subscription import Subscription

MANUAL = "manual"


def _app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "XrayHub"


@dataclass
class Binding:
    """Локальный порт → сервер. Сервер ищется по id, после обновления подписки — по имени."""
    port: int
    sub_id: str
    server_id: str = ""
    server_name: str = ""
    enabled: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])


@dataclass
class _Settings:
    xray_path: str = ""
    listen_lan: bool = False       # 0.0.0.0 вместо 127.0.0.1
    probe_url: str = DEFAULT_PROBE_URL
    loglevel: str = "warning"
    first_port: int = 10808
    close_to_tray: bool = True


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _app_dir() / "state.json"
        self.settings = _Settings()
        self.subscriptions: list[Subscription] = []
        self.servers: dict[str, list[Server]] = {MANUAL: []}
        self.bindings: list[Binding] = []
        self.collapsed: set[str] = set()   # sub_id свёрнутых групп

    def load(self) -> None:
        if not self.path.exists():
            return
        d = json.loads(self.path.read_text("utf-8"))
        self.settings = _Settings(**{k: v for k, v in d.get("settings", {}).items() if k in _Settings.__annotations__})
        self.subscriptions = [Subscription.from_dict(s) for s in d.get("subscriptions", [])]
        self.servers = {k: [Server.from_dict(s) for s in v] for k, v in d.get("servers", {}).items()}
        self.servers.setdefault(MANUAL, [])
        self.bindings = [Binding(**b) for b in d.get("bindings", [])]
        self.collapsed = set(d.get("collapsed", []))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "settings": asdict(self.settings),
            "subscriptions": [s.to_dict() for s in self.subscriptions],
            "servers": {k: [s.to_dict() for s in v] for k, v in self.servers.items()},
            "bindings": [asdict(b) for b in self.bindings],
            "collapsed": sorted(self.collapsed),
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.path)

    # --- выборки ---

    def groups(self) -> list[tuple[str, str]]:
        """(sub_id, название) в порядке отображения; «Ручные» — в конце, если не пусто."""
        out = [(s.id, s.name) for s in self.subscriptions]
        if self.servers.get(MANUAL):
            out.append((MANUAL, "Добавленные вручную"))
        return out

    def subscription(self, sub_id: str) -> Subscription | None:
        return next((s for s in self.subscriptions if s.id == sub_id), None)

    def resolve(self, b: Binding) -> Server | None:
        lst = self.servers.get(b.sub_id, [])
        found = next((s for s in lst if s.id == b.server_id), None) \
            or next((s for s in lst if s.name == b.server_name), None)
        if found and found.id != b.server_id:
            b.server_id = found.id
        return found

    def bindings_of(self, sub_id: str) -> list[Binding]:
        return sorted((b for b in self.bindings if b.sub_id == sub_id), key=lambda b: b.port)

    def binding(self, binding_id: str) -> Binding | None:
        return next((b for b in self.bindings if b.id == binding_id), None)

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
        self.subscriptions = [s for s in self.subscriptions if s.id != sub_id]
        self.servers.pop(sub_id, None)
        self.bindings = [b for b in self.bindings if b.sub_id != sub_id]
        self.collapsed.discard(sub_id)
