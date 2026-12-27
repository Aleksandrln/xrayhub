"""Тесты сверяют сообщения с русскими текстами: язык — эталонный, а не язык ОС. Здесь же — общие фикстуры."""
from types import SimpleNamespace

import pytest

from app import controller
from app.actions.subs import Subscriptions
from app.controller import Controller
from app.services import ports, tun
from app.state.catalog import MANUAL, Catalog
from app.state.models import Group, Subscription
from app.state.store import Store
from common import loopback, texts
from common.threads import ThreadPool
from engine import exes
from fakes import FakeCore, FakeFronts, servers
from helpers import run_now

texts.use("ru")


@pytest.fixture
def restore_language():
    """Для тестов, которые меняют язык."""
    yield
    texts.use("ru")


@pytest.fixture
def inline_pool(monkeypatch):
    """Задачи всех ThreadPool выполняются сразу, без потоков."""
    monkeypatch.setattr(ThreadPool, "submit", run_now)


@pytest.fixture
def no_save_delay(monkeypatch):
    monkeypatch.setattr(controller, "_SAVE_DELAY", 0)


@pytest.fixture
def ctrl(tmp_path, monkeypatch, no_save_delay):
    """Контроллер с пустым состоянием; подписки не загружаются."""
    monkeypatch.setattr(Subscriptions, "refresh", lambda self, sub_id: None)
    return Controller(Store(tmp_path))


@pytest.fixture
def two_subs(ctrl, monkeypatch):
    """(контроллер, подписка s, ручной сервер a, серверы подписки x, y, z). Задачи пулов не выполняются, порт 10809
    занят другой программой."""
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: None)
    monkeypatch.setattr(loopback, "port_free", lambda port: port != 10809)
    ctrl.subs.add(Subscription("s", "https://a.example.ru/1"))
    catalog = ctrl.store.catalog
    (sub,) = catalog.subscriptions
    catalog.set_servers(MANUAL, servers("trojan://pass@h.com:443#a"))
    catalog.set_servers(sub.id, servers("trojan://p@x.com:443#x", "trojan://p@x.com:444#y", "trojan://p@x.com:445#z"))
    return ctrl, sub, *catalog.servers_in(MANUAL), *catalog.servers_in(sub.id)


@pytest.fixture
def routing_ctrl(ctrl, monkeypatch, inline_pool):
    """(контроллер, группа g, applied): маршрутизация включена, у g порт 10808 и рабочий сервер. applied — состояния,
    переданные роутеру (None — остановлен)."""
    store = ctrl.store
    store.catalog.set_servers(MANUAL, servers("trojan://pass@h.com:443#a"))
    (srv,) = store.catalog.servers_in(MANUAL)
    g = Group("g", [Catalog.ref(srv)], working=srv.id, port=10808, enabled=True)
    store.groups[:] = [g]
    store.settings.routing_enabled = True
    store.settings.xray_path = "/opt/core/my-xray"
    monkeypatch.setattr(tun.processes, "running", lambda: [])
    monkeypatch.setattr(exes, "router_missing", lambda path: "")
    applied = []
    ctrl.tun._router = SimpleNamespace(apply=lambda config, state: applied.append(state), stop=lambda: None,
                                       close=lambda: None, running=False, declined=False, applied=applied)
    return ctrl, g, applied


@pytest.fixture
def routed(routing_ctrl, monkeypatch):
    """routing_ctrl, где ядру ничего не уходит: порт «передан ядру» — тест кладёт LOADED в Ports._loaded."""
    monkeypatch.setattr(ports.Ports, "apply", lambda self, want, listen, auth: None)
    monkeypatch.setattr(ports.Ports, "push", lambda self: None)
    return routing_ctrl


@pytest.fixture
def routed_core(routing_ctrl):
    """routing_ctrl с заглушками ядра и передних процессов: (контроллер, группа, applied, ядро, передние)."""
    c = routing_ctrl[0]
    return *routing_ctrl, FakeCore(c.ports), FakeFronts(c.ports)
