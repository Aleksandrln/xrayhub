"""app/services/health.py: когда рабочий сервер считается неотвечающим и что об этом узнаёт пользователь."""
from types import SimpleNamespace

import pytest

from app.services import health
from app.services.health import Health
from app.state.catalog import MANUAL
from app.state.models import GROUP, Group, Rule
from common.events import Event
from common.texts import T
from engine.status import GroupStats
from fakes import FakeCore, FakeFronts, drain, servers
from gui import notice, window
from gui.kit.theme import GREEN, RED, YELLOW
from gui.pages.groups.counters import Counters
from gui.pages.groups.shared import undo_free
from gui.present import group_status, rule_target, switch_status
from gui.tray import tray_menu

ASK, REPLY = GroupStats(up_bytes=100), GroupStats(up_bytes=100, down_bytes=100)


@pytest.fixture
def net(ctrl, monkeypatch, inline_pool):
    """Группа g (рабочий a, ещё b) и группа h (рабочий a), ядро — заглушка. up — имена отвечающих серверов и online —
    есть ли интернет; now — часы; asked — сколько было запросов через группу; hung — неотвечающий сервер молчит, а не
    отказывает сразу. Проверка — только в tick: start заглушен, настоящий — n.start."""
    c, store = ctrl, ctrl.store
    store.catalog.set_servers(MANUAL, servers("trojan://p@h.com:443#a", "trojan://p@h.com:444#b"))
    a, b = store.catalog.servers_in(MANUAL)
    ref = store.catalog.ref
    g = Group("g", [ref(a), ref(b)], working=a.id, port=10808, enabled=True)
    h = Group("h", [ref(a)], working=a.id, enabled=True)   # без порта
    store.groups[:] = [g, h]
    FakeCore(c.ports)
    FakeFronts(c.ports)
    n = SimpleNamespace(c=c, a=a, b=b, g=g, h=h, up={"a", "b"}, online=True, now=1000.0, asked=0, hung=False,
                        start=c.health.start)

    def answers(group, _url, slow=None):
        n.asked += 1
        if slow and n.hung and store.catalog.resolve(group).name not in n.up:
            slow[1]()
        return store.catalog.resolve(group).name in n.up

    def check_now(srvs, *_args):
        c.pings.ms |= {s.id: 5 if s.name in n.up else None for s in srvs}
        return True

    def tick(sec=2, **stats):
        n.now += sec
        c.health.tick({x.id: stats.get(x.name, GroupStats()) for x in store.groups})
        return [e for e in drain(c) if e[0] == Event.DOWN]

    monkeypatch.setattr(c.health, "start", lambda: None)
    monkeypatch.setattr(c.ports, "answers", answers)
    monkeypatch.setattr(health, "time", SimpleNamespace(monotonic=lambda: n.now, sleep=lambda s: None))
    monkeypatch.setattr("engine.backoff.time", SimpleNamespace(monotonic=lambda: n.now))
    monkeypatch.setattr(c.pings, "check_now", check_now)
    monkeypatch.setattr(c.pings, "online", lambda *a: n.online)
    n.tick, n.state = tick, lambda: c.health.state(a.id)
    c.sync()
    drain(c)
    return n


def test_checked_once_when_up(net):
    """Сервер поднят в ядре — одна проверка на сервер, а не на группу; без трафика больше не проверяется."""
    assert net.tick() == [] and net.asked == 1
    for _ in range(50):
        net.tick()
    assert net.asked == 1 and net.state() == Health.OK


def test_silence_starts_check(net):
    """Запросы без ответа 4 с — проверка; ответ другой группы на том же сервере значит, что он работает."""
    net.tick()
    net.tick(60)
    net.up.clear()
    net.tick(g=ASK)
    net.tick(g=ASK, h=REPLY)
    net.tick(g=ASK)
    assert net.asked == 1 and net.state() == Health.OK
    net.tick()
    assert net.tick() == [(Event.DOWN, net.a.id)] and net.state() == Health.DOWN


def test_calm_after_answer(net):
    """Сервер ответил на проверку: UDP без ответов не запускает её каждые 4 с."""
    net.tick()
    for _ in range(20):   # 40 с
        net.tick(g=ASK)
    assert net.asked == 4


def test_down_then_back(net):
    """Одно событие на сервер, пока он не отвечает; проверки — с растущими паузами; вернулся — сразу по трафику,
    снова перестал — снова событие, но не чаще раза в 5 мин."""
    net.up = {"b"}
    assert net.tick() == [(Event.DOWN, net.a.id)]
    assert [group_status(net.c, x) for x in (net.g, net.h)] == [(T.status.no_answer, RED)] * 2
    asked = net.asked
    assert all(net.tick() == [] for _ in range(30))   # 60 с: проверки через 5, 10, 20 с
    assert net.asked - asked == 3
    net.up = {"a", "b"}
    net.tick(g=REPLY)
    assert net.state() == Health.OK and group_status(net.c, net.g) == (T.status.running, GREEN)
    assert net.c.pings.alive(net.a.id)   # пинг обновлён
    net.up = {"b"}
    net.tick(300)
    net.tick(g=ASK)
    assert net.tick(10) == [(Event.DOWN, net.a.id)] and net.state() == Health.DOWN


def test_flapping(net):
    """Сервер то отвечает, то нет: событие — раз в 5 мин. Упал во время паузы и не ответил — событие после неё."""
    net.up = {"b"}
    assert net.tick() == [(Event.DOWN, net.a.id)]
    told = net.now
    for _ in range(3):
        net.tick(g=REPLY)
        net.tick(20, g=ASK)
        assert net.tick(10) == [] and net.state() == Health.DOWN
    while not (events := net.tick()):
        assert net.now - told < 400
    assert events == [(Event.DOWN, net.a.id)] and net.now - told >= 300
    assert all(net.tick() == [] for _ in range(300))   # 10 мин: сервер так и не ответил


def test_offline(net):
    """Не отвечает никто, и напрямую тоже — не вина сервера: без уведомления. Интернет есть, сервера нет — оно."""
    net.up, net.online = set(), False
    assert net.tick() == [] and net.state() == Health.OFFLINE
    assert group_status(net.c, net.g) == (T.status.offline, YELLOW)
    net.online = True
    assert net.tick(10) == [(Event.DOWN, net.a.id)]


@pytest.mark.parametrize("ticks", [0, 1])   # 0 — вернулись раньше, чем ядро прислало счётчики
def test_back_to_dead(net, ticks):
    """Ушли с неотвечающего сервера и вернулись: до итога проверки — «работает», затем снова событие."""
    net.up = {"b"}
    net.c.groups.set_enabled(net.h.id, False)
    assert net.tick() == [(Event.DOWN, net.a.id)]
    net.c.groups.pick(net.g.id, net.b.id)
    assert group_status(net.c, net.g) == (T.status.running, GREEN)
    for _ in range(ticks):
        net.tick()
        assert group_status(net.c, net.g) == (T.status.running, GREEN)
    net.c.groups.pick(net.g.id, net.a.id)
    assert group_status(net.c, net.g) == (T.status.running, GREEN) and not net.c.pings.alive(net.a.id)
    assert net.tick() == [(Event.DOWN, net.a.id)] and group_status(net.c, net.g) == (T.status.no_answer, RED)
    net.c.groups.pick(net.g.id, net.b.id)
    net.up = {"a", "b"}
    net.c.groups.pick(net.g.id, net.a.id)
    assert net.tick() == [] and group_status(net.c, net.g) == (T.status.running, GREEN)
    assert net.c.pings.alive(net.a.id)   # и пинг уже не «n/a»


@pytest.mark.parametrize("stage", ["запрос", "пинг"])
@pytest.mark.parametrize("back", [False, True])
def test_left_while_checked(net, monkeypatch, stage, back):
    """С неотвечающего сервера ушли во время проверки: группа впустую не пингуется, события нет. Сразу вернулись —
    проверка продолжается, а не начинается вторая: пинг группы один, за ним событие."""
    c, pinged, answers, check_now = net.c, [], net.c.ports.answers, net.c.pings.check_now
    c.groups.set_enabled(net.h.id, False)
    net.up = {"b"}

    def switch():
        c.groups.pick(net.g.id, net.b.id)
        net.tick()
        if back:
            c.groups.pick(net.g.id, net.a.id)
            net.tick()

    def slow_answers(group, url, slow=None):
        out = answers(group, url, slow)
        if stage == "запрос" and not out:
            switch()
        return out

    def slow_ping(*args):
        pinged.append(1)
        if stage == "пинг":
            switch()
        return check_now(*args)

    monkeypatch.setattr(c.ports, "answers", slow_answers)
    monkeypatch.setattr(c.pings, "check_now", slow_ping)
    events = net.tick()
    assert net.asked == 2   # по одному запросу на сервер
    assert len(pinged) == (1 if back or stage == "пинг" else 0)
    assert events == ([(Event.DOWN, net.a.id)] if back else [])
    assert group_status(c, net.g) == ((T.status.no_answer, RED) if back else (T.status.running, GREEN))
    if not back:
        monkeypatch.setattr(c.ports, "answers", answers)
        monkeypatch.setattr(c.pings, "check_now", check_now)
        c.groups.pick(net.g.id, net.a.id)
        assert net.tick() == [(Event.DOWN, net.a.id)]


def test_picked_checked_at_once(net, monkeypatch):
    """Выбранный сервер проверяется, как только поднят в ядре, а не по tick; молчит — группа пингуется, не дожидаясь
    конца запроса, и один раз. Дальнейшие проверки — запрос, затем пинг."""
    net.tick()
    net.c.groups.set_enabled(net.h.id, False)
    monkeypatch.setattr(net.c.health, "start", net.start)
    pings, sleeps, check_now = [], [], net.c.pings.check_now
    monkeypatch.setattr(net.c.pings, "check_now", lambda srvs, *a: pings.append(len(srvs)) or check_now(srvs, *a))
    monkeypatch.setattr(health.time, "sleep", sleeps.append)
    asked = net.asked
    net.c.groups.pick(net.g.id, net.b.id)
    assert net.asked == asked + 1 and not pings   # отвечает — группа не пингуется
    net.up, net.hung = {"b"}, True
    net.c.groups.pick(net.g.id, net.a.id)
    assert [e for e in drain(net.c) if e[0] == Event.DOWN] == [(Event.DOWN, net.a.id)]
    assert len(pings) == 1 and not sleeps
    net.up = {"a", "b"}
    net.tick(5)
    net.tick(5)
    assert net.state() == Health.OK
    net.up = {"b"}
    net.tick(60, g=ASK)
    net.tick(10)
    assert net.state() == Health.DOWN and pings == [2, 1, 2] and sleeps == [2]   # 1 — ожившего


def test_old_server_traffic(net):
    """Сервер сменился посреди интервала счётчиков: ответы прежнего — не повод считать новый работающим."""
    net.c.groups.set_enabled(net.h.id, False)
    net.c.groups.pick(net.g.id, net.b.id)
    for _ in range(3):
        net.tick(g=REPLY)
    net.up = {"b"}
    net.c.groups.pick(net.g.id, net.a.id)
    assert net.tick(g=REPLY) == [(Event.DOWN, net.a.id)]
    net.tick(g=REPLY)
    assert net.state() == Health.DOWN
    net.tick(g=REPLY)
    assert net.state() == Health.OK   # это уже ответы нового


def test_power_by_switch(net):
    """Кнопка и время работы — по факту включения: ни проверка, ни неотвечающий сервер их не гасят."""
    counters = Counters()
    counters.track(net.c)
    since = counters.since[net.g.id]
    net.c.groups.set_enabled(net.h.id, False)   # иначе a остался бы рабочим у h, и его отказ уже известен
    net.up = {"b"}
    for srv, state in ((net.b, T.status.running), (net.a, T.status.no_answer)):
        net.c.groups.pick(net.g.id, srv.id)
        for status in (T.status.running, state):
            assert group_status(net.c, net.g)[0] == status
            assert switch_status(net.c, net.g) == (T.status.running, GREEN)
            counters.track(net.c)
            assert counters.since[net.g.id] == since
            net.tick()
    net.c.groups.set_enabled(net.g.id, False)
    counters.track(net.c)
    assert switch_status(net.c, net.g)[0] == T.status.off and net.g.id not in counters.since


def test_second_group_picks_dead(net):
    """Неотвечающий сервер выбрали ещё в одной группе: проверка сразу и событие, статус первой не сбрасывается."""
    net.up = {"b"}
    net.c.groups.set_enabled(net.h.id, False)
    net.tick()
    net.tick(5)
    net.c.groups.set_enabled(net.h.id, True)
    assert net.state() == Health.DOWN
    assert net.tick() == [(Event.DOWN, net.a.id)]
    assert all(net.tick() == [] for _ in range(30))


def test_core_restarted(net):
    """Ядро перезапущено, выбор прежний: сервер проверяется заново, второго события нет."""
    net.up = {"b"}
    net.tick()
    core = net.c.ports.core
    live, core.live = core.live, {}
    net.tick()
    core.live = live
    assert net.state() == Health.CHECKING
    assert net.tick() == [] and net.state() == Health.DOWN


def test_check_failed(net, monkeypatch):
    """Временный xray не запустился: состояние неизвестно, проверка повторяется с паузами."""
    net.up = {"b"}
    with monkeypatch.context() as m:
        m.setattr(net.c.pings, "check_now", lambda *a: False)
        net.tick()
        net.tick()
        assert net.asked == 1 and net.state() == Health.CHECKING
    assert net.tick(5) == [(Event.DOWN, net.a.id)]


@pytest.fixture
def faces(net, monkeypatch):
    """Окно программы и уведомление без Slint. shown — что показано: группы тоста (toast) и уведомления (notice);
    front — окно впереди, busy — экран занят, hovered — курсор над уведомлением; timers — отсчёты уведомления."""
    face, status = SimpleNamespace(tall=78, views=[]), SimpleNamespace(toast="", down=[])
    n = SimpleNamespace(front=False, busy=False, hovered=False, timers=[], calls=[], face=face, status=status)
    face.show, face.hide = lambda: n.calls.append("show"), lambda: n.calls.append("hide")
    monkeypatch.setattr(notice, "slint", SimpleNamespace(
        TimerMode=SimpleNamespace(SingleShot=1),
        Timer=lambda: SimpleNamespace(start=lambda mode, ms, f: n.timers.append(f), stop=lambda: None)))
    monkeypatch.setattr(notice.ui, "model", list)
    monkeypatch.setattr(notice.ui, "retranslate", lambda component: None)
    monkeypatch.setattr(notice.winpopup.Popup, "hovered", lambda self: n.hovered)
    monkeypatch.setattr(notice.winpopup, "busy", lambda: n.busy)
    monkeypatch.setattr(notice.winapi, "in_front", lambda: n.front)
    win = n.win = window.MainWindow.__new__(window.MainWindow)
    vars(win).update(ctrl=net.c, visible=True, ui=SimpleNamespace(Status=status),
                     _toast_timer=SimpleNamespace(start=lambda *a: None), bind=lambda target, **handlers: None,
                     show_group=n.calls.append, bring_up=lambda: n.calls.append("up"), later=lambda *a: None,
                     groups=SimpleNamespace(add_traffic=lambda stats: None, refresh=None))
    n.alerts = win._alerts = notice.DownAlerts(win, SimpleNamespace(DownNotice=lambda: face))

    def cards(views):
        """У группы, которая ушла с неотвечающего сервера, — ещё "left"."""
        return [(c["group"], c["name"], c["other"], *["left"] * c["left"]) for v in views for c in v["cards"]]

    n.toast = lambda: cards(status.down)
    n.notice = lambda: cards(face.views) if n.alerts._notice.shown else []
    return n


def test_down_rows(net, monkeypatch):
    """Строка — у каждой группы, замена — своя, даже если сервер общий; у группы с замком и без живых серверов
    замены нет; групп больше, чем строк, — «ещё N»."""
    monkeypatch.setattr(notice.ui, "model", list)
    down = notice._DownGroups(SimpleNamespace(ctrl=net.c))
    assert not down.update() and not down and down.model() == []
    net.up = {"b"}
    net.tick()
    assert down.update() and not down.update()
    first, second = down.model()[0]["cards"]
    ping = T.units.ms.format(n=5)
    assert [first[k] for k in ("group", "name", "other", "ping", "ping_tone")] == ["g", "a", "b", ping, GREEN]
    assert [second[k] for k in ("group", "name", "other", "note")] == ["h", "a", "", T.health.no_spare]
    net.g.locked = True
    assert down.update()
    first = down.model()[0]["cards"][0]
    assert (first["other"], first["note"]) == ("", T.health.locked)
    down._rows *= 4
    view = down.model()[0]
    assert len(view["cards"]) == 5 and view["more"] == T.groups.more.format(n=3)


def test_where_shown(net, faces):
    """Пользователь в окне программы — тост; окно скрыто или впереди другая программа — уведомление в углу экрана;
    экран занят — оно ждёт и показывается, когда освободится."""
    win, rows = faces.win, [("g", "a", "b"), ("h", "a", "")]
    net.up = {"b"}
    net.tick()

    def show():
        faces.alerts.hide_notice()
        faces.alerts.clear_toast()
        win._on_down(net.a.id)
        return faces.toast(), faces.notice()

    assert show() == ([], rows)
    faces.front = True
    assert show() == (rows, [])
    win.visible = False
    assert show() == ([], rows)
    faces.busy = True
    assert show() == ([], [])
    win._on_stats({}, {})
    assert faces.notice() == []
    faces.busy = False
    win._on_stats({}, {})
    assert faces.notice() == rows and not faces.alerts._held
    net.c.store.settings.notify_down = False
    assert show() == ([], [])
    win.visible = True
    assert show() == ([], [])


def test_toast_on_open(net, faces):
    """Пользователь перешёл в окно, а сервер не сменён — тост вместо уведомления, по одному на переход; другой тост
    («Вернуть») не затирается, этот — после него. Группу выключили — строки нет; крестик убирает весь тост."""
    win, alerts, rows = faces.win, faces.alerts, [("g", "a", "b"), ("h", "a", "")]
    net.up = {"b"}
    net.tick()
    win._on_down(net.a.id)
    faces.front = True
    alerts.watch_front()
    assert (faces.toast(), faces.notice()) == (rows, [])
    win._on_toast_timeout()
    alerts.watch_front()
    assert faces.toast() == []
    faces.front = False
    alerts.watch_front()
    faces.front = True
    faces.status.toast = "другой"
    alerts.watch_front()
    assert faces.toast() == []
    win._on_toast_timeout()
    alerts.watch_front()
    assert faces.toast() == rows
    win._on_toast_timeout()
    faces.status.toast = "другой"
    alerts.open(net.h.id)   # «Открыть» в уведомлении, пункт меню трея
    assert faces.calls[-2:] == ["up", net.h.id] and faces.toast() == rows and not faces.status.toast
    alerts._on_act(net.g.id)
    left = [("g", "a", "b", "left"), rows[1]]
    assert net.g.working == net.b.id and faces.toast() == left
    alerts._on_open(net.h.id)   # щелчок по строке
    assert faces.calls[-1] == net.h.id and faces.toast() == left
    net.c.groups.set_enabled(net.h.id, False)
    alerts.refresh()
    assert faces.toast() == left[:1]
    alerts._on_close()
    alerts.refresh()
    assert faces.toast() == []


def test_notice_window(net, faces):
    """Уведомление: кнопка меняет сервер группы, не открывая окно, и становится «Вернуть»; та возвращает и сервер, и
    прежнюю строку; под курсором не исчезает; сервер снова отвечает — закрывается."""
    n, alerts, rows = faces.alerts._notice, faces.alerts, [("g", "a", "b"), ("h", "a", "")]
    alerts.tell()
    alerts.refresh()
    assert faces.calls == []   # серверы отвечают
    net.up = {"b"}
    net.tick()
    alerts.tell()
    alerts.tell()
    assert faces.calls == ["show"] and faces.notice() == rows
    faces.hovered = True
    faces.timers[-1]()
    assert faces.calls == ["show"]
    asked = len(faces.timers)
    n._on_act(net.g.id)
    assert faces.calls == ["show", net.g.id] and net.g.working == net.b.id
    assert faces.notice() == [("g", "a", "b", "left"), rows[1]] and len(faces.timers) == asked + 1
    n._on_act(net.g.id)
    assert net.g.working == net.a.id and faces.notice() == rows
    net.up = {"a", "b"}
    net.tick(g=REPLY, h=REPLY)
    net.tick(g=REPLY, h=REPLY)
    alerts.refresh()
    assert faces.calls[3:] == ["hide"]
    alerts.refresh()
    n.hide()
    assert faces.calls[3:] == ["hide"]


def test_back_checked_again(net, faces):
    """Вернули неотвечающий сервер: строка видна и пока он проверяется; ответил — исчезает."""
    net.h.enabled = False
    net.c.sync()
    net.up, faces.front = {"b"}, True
    net.tick()
    faces.alerts.tell()
    faces.alerts._on_act(net.g.id)
    net.c.sync()
    net.tick()
    faces.alerts.refresh()
    assert faces.toast() == [("g", "a", "b", "left")]
    faces.alerts._on_act(net.g.id)
    net.c.sync()
    assert net.state() == Health.CHECKING and faces.toast() == [("g", "a", "b")]
    faces.alerts.refresh()
    assert faces.toast() == [("g", "a", "b")]
    net.up.add("a")
    net.tick()
    faces.alerts.refresh()
    assert net.state() == Health.OK and faces.toast() == []


def test_back_while_core_switches(net, faces, monkeypatch):
    """Вернули сервер, который не отвечает и в другой группе, а ядро ещё ведёт группу через замену: строка та же."""
    net.up, faces.front = {"b"}, True
    net.tick()
    faces.alerts.tell()
    rows = faces.toast()
    faces.alerts._on_act(net.g.id)
    net.c.sync()
    monkeypatch.setattr(net.c.ports, "held", lambda: {net.g.id: net.b.id, net.h.id: net.a.id})
    faces.alerts._on_act(net.g.id)
    faces.alerts.refresh()
    assert net.state() == Health.DOWN and faces.toast() == rows


def test_left_in_window(net, faces):
    """С неотвечающего сервера ушли щелчком в окне, тоста о нём уже нет — он появляется с «Вернуть». Ушли с
    работающего или уведомления выключены — нет; закрылся — вернуться уже нельзя."""
    alerts, back = faces.alerts, [("g", "a", "b", "left")]
    faces.front = True

    def go(server):
        net.c.groups.pick(net.g.id, server.id)
        net.c.sync()
        alerts.refresh()
        return [x for x in faces.toast() if x[0] == "g"]

    net.tick()
    alerts.refresh()
    assert go(net.b) == go(net.a) == []
    net.up = {"b"}
    net.tick()
    alerts.refresh()
    assert faces.toast() == [] and go(net.b) == back
    assert go(net.a) == [("g", "a", "b")]
    net.tick()
    faces.win._on_toast_timeout()
    net.c.store.settings.notify_down = False
    assert go(net.b) == []
    net.c.store.settings.notify_down = True
    alerts.refresh()
    assert faces.toast() == []


def test_back_to_replaced_free(net, faces):
    """Неотвечающий свободный сервер заменён другим: «Вернуть» — в сообщении о нём, а не в отдельном тосте, и ставит
    его в слот снова. Закреплённый убран из группы — возвращать некуда."""
    c, g = net.c, net.g
    c.store.groups[:] = [g]
    g.pinned, g.free, faces.front, net.up = [], c.store.catalog.ref(net.a), True, {"b"}
    c.sync()
    net.tick()
    faces.alerts.refresh()
    undo_free(faces.win, c.groups.set_free(g.id, net.b))
    assert faces.toast() == [("g", "a", "b", "left")] and not faces.status.toast and g.free.server_id == net.b.id
    faces.alerts._on_act(g.id)
    assert (g.free.server_id, g.working) == (net.a.id, net.a.id) and [x[:2] for x in faces.toast()] == [("g", "a")]
    change = c.groups.set_free(g.id, net.b)
    faces.alerts.refresh()
    assert not faces.win.offers_back(g.id, net.b.id)   # замена другого сервера: у неё свой тост
    c.groups.revert_free(change)
    c.groups.pin(g.id)
    c.groups.add_pinned(g.id, net.b)
    faces.alerts.refresh()
    c.groups.remove_server(g.id, net.a.id)
    faces.alerts.refresh()
    assert g.working == net.b.id and faces.toast() == []


def test_shown_in_rules_and_tray(net):
    """Правило в группу с неотвечающим сервером — красное, хотя маршрут прежний; в меню трея — строка группы."""
    net.up = {"b"}
    net.tick()
    target = rule_target(net.c, Rule(processes=["a.exe"], action=GROUP, group_id=net.g.id))
    assert target["dot_tone"] == target["detail_tone"] == RED and T.status.no_answer in target["detail"]
    assert (f"g\t{T.status.no_answer}", ("down", net.g.id)) in tray_menu(net.c)
