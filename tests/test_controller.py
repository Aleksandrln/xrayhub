"""Controller: вид окна, отложенная запись state.json, порт для запросов программы, версии ядер."""
import json
import threading
from dataclasses import replace

from app import controller
from app.controller import Controller
from app.state.catalog import MANUAL, Catalog
from app.state.models import Group, Subscription
from app.state.store import Store
from common.events import Event
from common.texts import T
from engine import exes
from fakes import LOADED, FakeCore, FakeFronts, drain, loaded, saved, servers


def test_collapsed_persists(ctrl):
    ctrl.subs.add(Subscription("a", "https://a.example.ru/1"))
    ctrl.subs.add(Subscription("b", "https://a.example.ru/2"))
    a, b = (s.id for s in ctrl.store.catalog.subscriptions)
    ctrl.set_collapsed(a, True)
    ctrl.set_collapsed(b, True)
    ctrl.set_collapsed(b, False)
    s = saved(ctrl)
    assert s.collapsed == {a}
    ctrl.subs.remove(a)
    assert ctrl.store.collapsed == set()


def test_view_persists_and_old_file_reads(tmp_path):
    """Файл без вида окна и времени загрузки подписки читается без сброса: новые поля — по умолчанию."""
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 1, "subscriptions": [{"name": "a", "url": "https://a/1", "id": "s1"}],
                                "groups": [{"name": "g", "id": "g1"}]}), "utf-8")
    s = loaded(tmp_path)
    assert s.catalog.subscriptions[0].updated == 0 and s.view.grouping == "sub"
    c = Controller(s)
    c.set_view(grouping="country", sort="ping", alive=True)
    c.set_collapsed("country:DE", True)
    s2 = saved(c)
    assert (s2.view.grouping, s2.view.sort, s2.view.alive) == ("country", "ping", True)


def test_saves_batched(tmp_path, monkeypatch):
    """Изменения из интерфейса подряд — одна запись state.json, в фоне; закрытие пишет сразу."""
    c = Controller(Store(tmp_path))
    gate, writes = threading.Event(), []
    monkeypatch.setattr(controller.time, "sleep", lambda _s: gate.wait(5))
    monkeypatch.setattr(c.store, "save", lambda: writes.append(c.store.view.sort))   # не записи прежних тестов
    c.set_view(sort="ping")
    c.set_collapsed("country:DE", True)
    c.set_view(sort="name")
    assert writes == []
    gate.set()
    c._saves.submit(lambda: None).result()   # пул save однопоточный: запись уже прошла
    assert writes == ["name"]
    c.set_view(sort="ping")
    c.close()
    assert writes == ["name", "ping"]


def test_sync_reuses_unchanged_fragments(ctrl):
    ctrl.store.catalog.set_servers(MANUAL, servers("trojan://pass@h.com:443#a", "trojan://pass@h.com:444#b"))
    a, b = ctrl.store.catalog.servers_in(MANUAL)
    core, fronts = FakeCore(ctrl.ports), FakeFronts(ctrl.ports)
    ga = Group("a", [Catalog.ref(a), Catalog.ref(b)], working=a.id, port=1080, enabled=True)
    gb = Group("b", [Catalog.ref(a), Catalog.ref(b)], working=a.id, port=1081, enabled=True)
    ctrl.store.groups[:] = [ga, gb]
    ctrl._sync()
    assert core.applied[0][1] == {f"{kind}-{g.id}": g.id for g in (ga, gb) for kind in ("port", "app")}
    assert set(fronts.specs) == {1080, 1081}
    gb.working = b.id
    ctrl._sync()
    (first, _), (second, _) = core.applied
    assert second[ga.id] is first[ga.id]
    assert second[gb.id] is not first[gb.id] and second[gb.id].outbounds != first[gb.id].outbounds
    assert {1081} in fronts.restarted                                    # сменился сервер — соединения порта
    fronts.restarted.clear()
    ga.enabled = False
    ctrl._sync()
    assert list(core.applied[-1][0]) == [gb.id] and core.applied[-1][0][gb.id] is second[gb.id]
    assert set(fronts.specs) == {1081} and not any(fronts.restarted)


def test_group_port(ctrl, monkeypatch):
    """Порт для запросов программы: выбранной работающей группы, иначе первой работающей; нет таких — None."""
    ga, gb, gc = Group("a", port=1080, enabled=True), Group("b", port=1081, enabled=True), Group("c", port=1082)
    ctrl.store.groups.extend([ga, gb, gc])
    ctrl.ports._loaded = {g.id: LOADED for g in (ga, gb, gc)}

    def port():
        if not (opening := ctrl._group_port()):
            return 0
        with opening as p:
            return p
    monkeypatch.setattr(ctrl.ports._fronts, "up", lambda port: True)
    assert port() == 1080
    ctrl.store.selected = gb.id
    assert port() == 1081
    ctrl.store.selected, ga.enabled, gb.enabled = gc.id, False, False   # выключенная не в счёт
    assert port() == 0


def test_check_cores(ctrl, monkeypatch):
    """Версии ядер для тоста «Сохранено»: номера, предупреждение о непроверенной версии xray и о роутере, которого нет
    или который не запускается; ошибка xray — без версий."""
    xray = exes._tested("xray")
    monkeypatch.setattr(exes, "check_xray", lambda path: (True, "Xray 1.2.3 (Xray, Penetrates Everything.)"))
    monkeypatch.setattr(exes, "check_router", lambda path: (True, "sb-router, sing-box v1.14.2"))
    ok, versions, notes = ctrl.check_cores()
    assert ok and versions == "xray 1.2.3 · sing-box 1.14.2" and "1.2.3" in notes and xray in notes
    monkeypatch.setattr(exes, "check_xray", lambda path: (True, f"Xray {xray} (Xray, Penetrates Everything.)"))
    monkeypatch.setattr(exes, "check_router", lambda path: (False, "нет"))
    assert ctrl.check_cores() == (True, f"xray {xray}", "нет")
    monkeypatch.setattr(exes, "usable_xray", lambda path: ("own", "старый"))
    assert ctrl.check_cores() == (True, f"xray {xray}", T.xray.fallback.format(problem="старый") + " · нет")
    monkeypatch.setattr(exes, "check_xray", lambda path: (False, "Не найден"))
    assert ctrl.check_cores() == (False, "Не найден", "")


def test_old_xray_replaced(ctrl, monkeypatch, inline_pool):
    """Перезапуск ядра со старым xray в настройках: ядро, порты и пинги — на встроенном, тост; путь в настройках
    прежний."""
    ctrl.store.settings.xray_path = "old"
    monkeypatch.setattr(exes, "usable_xray", lambda path: ("own", "старый") if path == "old" else (path, ""))
    pinged = []
    monkeypatch.setattr(ctrl.pings, "check", lambda servers, xray, *a: pinged.append(xray))
    ctrl.restart_core()
    ctrl.probe.ping([])
    assert ctrl.ports.xray == "own" and pinged == ["own"] and ctrl.store.settings.xray_path == "old"
    assert (Event.ERROR, T.xray.fallback.format(problem="старый")) in drain(ctrl)


def test_xray_note(ctrl, monkeypatch):
    """Предупреждение под путём к xray: заменён встроенным, не проверялся, не запускается; подходит — пусто."""
    answers = {"old": ("own", "старый"), "own": ("own", ""), "new": ("new", ""), "bad": ("bad", "")}
    lines = {"own": (True, f"Xray {exes._tested('xray')}"), "new": (True, "Xray 99.1"), "bad": (False, "сбой")}
    monkeypatch.setattr(exes, "usable_xray", answers.get)
    monkeypatch.setattr(exes, "check_xray", lines.get)

    def note(path):
        ctrl.store.settings.xray_path = path
        return ctrl.xray_note()
    assert note("old") == T.settings.xray_replaced.format(problem="старый")
    assert note("own") == "" and "99.1" in note("new") and note("bad") == "сбой"


def test_empty_xray_path_is_bundled(ctrl, monkeypatch, inline_pool):
    """Поле пути к xray очищено — в настройках сразу путь встроенного."""
    ctrl.store.settings.xray_path = "old"
    monkeypatch.setattr(exes, "find_exe", lambda name: "own")
    ctrl.update_settings(replace(ctrl.store.settings, xray_path=""))
    assert ctrl.store.settings.xray_path == ctrl.ports.xray == "own"
