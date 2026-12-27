"""Контроллер без xray и роутера: заглушки ядра и передних процессов, чтение сохранённого состояния. Фикстуры на них —
в conftest.py."""
import contextlib
from pathlib import Path

from app.controller import Controller
from app.services import ports
from app.state.store import Store
from common.parser.models import Server
from common.parser.parse import parse_text
from engine.status import State, Status
from engine.xray import config as xray_config

LOADED = ports._Loaded(("", ""), xray_config.Fragment("", gen=1))   # Ports._loaded: сервер передан ядру


class FakeCore:
    """Ядро без xray: apply запоминает фрагменты и пользователей хаба, они сразу «подняты» (live)."""

    def __init__(self, ports_: ports.Ports, on_apply=None):
        self.applied, self.live, self.hub_port, self.on_apply = [], {}, 20001, on_apply
        ports_.core, ports_.status = self, Status(State.RUNNING)

    @property
    def active(self):
        return set(self.live)

    def apply(self, frags, users, port_rules=()):
        self.applied.append((dict(frags), dict(users)))
        self.port_rules = list(port_rules)
        self.live = dict(frags)
        if self.on_apply:
            self.on_apply(frags)

    def start(self):
        pass

    def stop(self):
        self.live = {}


class FakeFronts:
    """Передние процессы без xray: порт открыт сразу."""

    def __init__(self, ports_: ports.Ports):
        self.specs, self.restarted, self.temporary_specs = {}, [], []
        ports_._fronts = self

    def apply(self, want):
        self.specs = dict(want)

    def restart(self, ports_):
        self.restarted.append(set(ports_))

    def up(self, port):
        return port in self.specs

    @contextlib.contextmanager
    def temporary(self, spec):
        self.temporary_specs.append(spec)
        yield 50000

    def close(self):
        pass


def servers(*links: str) -> list[Server]:
    """Серверы по ссылкам."""
    return parse_text("\n".join(links))[0]


def loaded(path: Path) -> Store:
    """Состояние, прочитанное из каталога заново."""
    store = Store(path)
    store.load()
    return store


def saved(c: Controller) -> Store:
    """Отложенная запись state.json — сейчас (ThreadPool.submit бывает подменён); итог — прочитанное заново."""
    c._save_later()
    return loaded(c.store.path.parent)


def drain(c: Controller) -> list[tuple]:
    """События из очереди контроллера."""
    events = []
    while not c.events.empty():
        events.append(c.events.get())
    return events


def _aim(target: dict) -> str:
    return target.get("group") or target["action"]


def verdicts(c: Controller) -> list[str]:
    """Цели действующих правил пользователя у роутера по порядку: id группы, DIRECT или BLOCK."""
    return [_aim(r) for r in c.tun._router.applied[-1]["rules"]]


def others_verdict(c: Controller) -> str:
    """Цель «Все остальные» у роутера."""
    return _aim(c.tun._router.applied[-1]["others"])
