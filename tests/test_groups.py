"""app/actions/groups.py: серверы групп, свободный слот, закреплённые, замок, порты, порядок."""
from app.actions.groups import free_port
from app.state.models import Group, Rule, Subscription
from common.parser.models import Server
from fakes import saved, servers


def test_group_swap(ctrl):
    b, a = ctrl.groups.add("b"), ctrl.groups.add("a")                # новая — первой
    assert ctrl.store.groups == [a, b]
    x = Group("x", auto_port=True)
    ctrl.store.groups.insert(1, x)
    assert ctrl.store.groups.near(b) == (x, None) and ctrl.store.groups.near(x) == (a, b)
    ctrl.groups.swap(b.id, x.id)
    s = saved(ctrl)
    assert [(g.name, g.auto_port) for g in s.groups] == [("a", False), ("b", False), ("x", True)]


def test_connect_free_slot(two_subs):
    """Клик по серверу: свободный слот выбранной группы, закреплённый — только рабочий; «Вернуть» — шаг назад."""
    c, sub, a, x, y, z = two_subs
    assert c.groups.connect(x) is None                                # групп нет — новая со свободным портом, включена
    (g,) = c.store.groups
    assert (g.name, g.pinned, g.free.server_id, g.working, g.port, g.enabled) == ("x", [], x.id, x.id, 10808, True)
    assert c.store.selected_group() is g

    change = c.groups.connect(y)                                      # прежний свободный уходит
    assert (g.free.server_id, c.store.catalog.resolve(g)) == (y.id, y)
    assert (change.old_name, change.new_name) == ("x", "y")
    assert c.groups.connect(y) is None                                # он уже свободный — ничего не заменено
    c.groups.pin(g.id)                                          # булавка: в закреплённые, слот пуст, рабочий тот же
    assert ([r.server_id for r in g.pinned], g.free, g.working) == ([y.id], None, y.id)
    assert c.groups.connect(z) is None                                # слот был пуст — заменять нечего
    assert (g.free.server_id, g.working) == (z.id, y.id)              # рабочий закреплённый — не переключается
    c.groups.connect(y)                                         # закреплённый: только рабочий, свободный не меняется
    assert (g.free.server_id, g.working) == (z.id, y.id)
    c.groups.connect(z)
    c1 = c.groups.connect(x)
    c2 = c.groups.connect(a)                                          # быстрые клики: в слоте последний
    assert g.free.server_id == a.id
    c.groups.revert_free(c2)                                          # «Вернуть» откатывает на один шаг
    assert (g.free.server_id, g.working) == (x.id, x.id)
    c.groups.revert_free(c1)
    assert (g.free.server_id, g.working) == (z.id, z.id)

    other = c.groups.add("g")                                   # новая пустая группа выбрана, со свободным портом
    assert (other.port, c.store.selected_group()) == (10810, other)  # 10809 занят другой программой
    c.groups.connect(x)
    assert (other.free.server_id, other.enabled) == (x.id, True)

    change = c.groups.set_free(g.id, x)                               # выбор в карточке: не выбранная группа
    assert (g.free.server_id, g.working, c.store.selected_group()) == (x.id, x.id, g)
    assert (change.old_name, change.new_name) == ("z", "x")


def test_same_link_in_two_subs(two_subs):
    """Одна ссылка в двух подписках — два сервера с разными id: оба закрепляются, рабочим выбирается каждый."""
    c, sub, a, x, y, z = two_subs
    c.store.catalog.subscriptions.append(Subscription("t", "https://b.example.ru/1", id="t"))
    c.store.catalog.set_servers("t", servers(x.raw))
    (x2,) = c.store.catalog.servers_in("t")
    assert x2.id != x.id and Server.from_dict(x2.to_dict()).id == x2.id
    g = c.groups.add("g")
    c.groups.add_pinned(g.id, x)
    c.groups.add_pinned(g.id, x2)
    assert [r.sub_id for r in g.pinned] == [sub.id, "t"]
    c.groups.pick(g.id, x2.id)
    assert c.store.catalog.resolve(g) is x2


def test_pins(two_subs):
    c, sub, a, x, y, z = two_subs
    g = c.groups.add("g")
    for s in (x, y):
        c.groups.add_pinned(g.id, s)                                  # «Добавить сервер»: в конец закреплённых
    assert ([r.server_id for r in g.pinned], g.working) == ([x.id, y.id], x.id)
    c.groups.connect(z)
    c.groups.pick(g.id, x.id)                                         # клик по закреплённому в карточке
    assert (g.working, g.free.server_id) == (x.id, z.id)
    c.groups.unpin(g.id, y.id)                                        # в свободный, свободный — на его место
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == ([x.id, z.id], y.id, x.id)
    c.groups.remove_server(g.id, z.id)
    c.groups.unpin(g.id, x.id)
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == ([y.id], x.id, x.id)
    c.groups.remove_server(g.id, y.id)
    c.groups.pin(g.id)
    c.groups.unpin(g.id, x.id)                                        # слот пуст — просто переходит в него
    assert (g.pinned, g.free.server_id, g.working) == ([], x.id, x.id)
    c.groups.add_pinned(g.id, x)                                      # свободный — закрепляется
    assert ([r.server_id for r in g.pinned], g.free) == ([x.id], None)
    c.groups.add_pinned(g.id, y)
    c.groups.connect(z)
    c.groups.remove_server(g.id, z.id)                            # рабочий убран — первый закреплённый
    assert (g.free, g.working) == (None, x.id)
    c.groups.remove_server(g.id, x.id)
    assert g.working == y.id
    c.groups.remove_server(g.id, y.id)                            # серверов нет: рабочего нет, включение недоступно
    c.groups.set_enabled(g.id, True)
    assert (g.refs, g.working, g.enabled) == ([], "", False)

    g2 = c.groups.add("g")
    assert g2.name == "g (2)"
    c.groups.add_pinned(g2.id, x)
    c.groups.add_pinned(g.id, x)                                      # один сервер в двух группах
    c.groups.connect(a)
    c.subs.remove(sub.id)                              # серверы подписки уходят, группы остаются
    assert [r.server_id for r in g2.refs] == [a.id] and g2.working == a.id and not g.refs


def test_locked(two_subs):
    """Замок: серверы и рабочий заблокированной группы не меняются, кроме нового закреплённого; порт и включение —
    меняются; сохраняется."""
    c, sub, a, x, y, z = two_subs
    g = c.groups.new(x)
    c.groups.add_pinned(g.id, y)
    change = c.groups.connect(z)
    c.groups.set_locked(g.id, True)
    before = ([r.server_id for r in g.pinned], g.free.server_id, g.working)
    assert c.groups.connect(a) is None and c.groups.set_free(g.id, a) is None
    c.groups.revert_free(change)
    c.groups.pick(g.id, y.id)
    c.groups.pin(g.id)
    c.groups.unpin(g.id, y.id)
    c.groups.remove_server(g.id, z.id)
    c.pings.ms[y.id] = 10
    c.probe.choose_fastest(g.id)
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == before
    c.groups.add_pinned(g.id, a)                                      # «Копировать в группу»: рабочий тот же
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == (before[0] + [a.id], *before[1:])
    c.groups.set_enabled(g.id, False)
    assert c.groups.set_port(g.id, 2000) == "" and (g.port, g.enabled) == (2000, False)
    s = saved(c)
    assert s.groups.get(g.id).locked
    c.groups.set_locked(g.id, False)
    c.groups.pick(g.id, y.id)
    assert g.working == y.id


def test_to_free(two_subs):
    """Стрелка строки сервера: в свободный слот, выбор не меняется; у заблокированной рабочий тот же."""
    c, sub, a, x, y, z = two_subs
    g, h = c.groups.new(x), c.groups.add("h")
    change = c.groups.to_free(g.id, y)                                # как клик: свободный и рабочий — y
    assert (g.free.server_id, g.working, c.store.selected_group()) == (y.id, y.id, h)
    assert (change.old_name, change.new_name) == ("x", "y")
    assert c.groups.to_free(g.id, y) is None and g.free.server_id == y.id   # уже в группе — ничего
    c.groups.set_locked(g.id, True)
    assert c.groups.to_free(g.id, z) is None                          # рабочий свободный y закрепляется
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == ([y.id], z.id, y.id)
    c.groups.to_free(g.id, a)                                         # рабочий закреплённый — прежний свободный уходит
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == ([y.id], a.id, y.id)
    c.groups.set_locked(h.id, True)
    c.groups.to_free(h.id, x)                                         # у группы без рабочего — рабочий
    assert (h.free.server_id, h.working) == (x.id, x.id)


def test_ports(two_subs):
    c, sub, a, x, y, z = two_subs
    g = c.groups.new(x)
    g2 = c.groups.new(y)
    assert (g.port, g2.port) == (10808, 10810)
    assert c.groups.set_port(g.id, 10810) == "порт 10810 уже у группы «y»"
    assert c.groups.set_port(g.id, 70000) == "порт должен быть от 1024 до 65535"
    assert c.groups.set_port(g.id, 80) == "порт должен быть от 1024 до 65535"
    assert c.groups.set_port(g.id, 0) == "порт должен быть от 1024 до 65535"
    assert g.port == 10808                                     # ошибка — ничего не меняется
    assert c.groups.set_port(g.id, 2000) == ""
    assert (g.port, g.enabled) == (2000, True)
    g3 = c.groups.add("p")
    c.groups.set_all(True)                                            # группы без сервера не включаются
    assert (g.enabled, g2.enabled, g3.enabled) == (True, True, False)
    c.groups.remove(g3.id)
    c.groups.set_enabled(g2.id, False)
    c.groups.set_all(False)
    c.groups.set_all(False)                                           # повторное выключение помнит прежние
    assert (g.enabled, g2.enabled, g.resume, g2.resume) == (False, False, True, False)
    c.groups.set_all(True)                                            # включаются только бывшие включёнными
    assert (g.enabled, g2.enabled, g.resume) == (True, False, False)
    assert c.groups.set_port(g2.id, 10811) == "" and g2.port == 10811
    c.groups.remove(g2.id)
    assert free_port(c.store) == 10808                                # наибольший порт ушёл — снова с первого


def test_release_port(two_subs):
    """«Освободить порт»: группа работает без порта, включение его не назначает; «Вернуть» — прежний, если он не
    у другой группы; «Включить локальный прокси» — свободный, группа под приложения становится обычной."""
    c, sub, a, x, y, z = two_subs
    g = c.groups.new(x)
    assert c.groups.open_port(g.id) == 0 and c.groups.release_port(g.id) == 10808
    assert (g.port, g.enabled) == (0, True) and c.groups.release_port(g.id) == 0
    c.groups.set_enabled(g.id, False)
    c.groups.set_enabled(g.id, True)
    assert (g.port, g.enabled) == (0, True)
    assert c.groups.revert_port(g.id, 10808) == "" and g.port == 10808
    c.groups.release_port(g.id)
    other = c.groups.new(y)
    assert other.port == 10808 and "10808" in c.groups.revert_port(g.id, 10808) and g.port == 0
    c.rules.save(Rule("tg", ["tg.exe"]))
    c.apps.move_to_server({c.store.rules[0].id: []}, z)
    auto = c.store.server_group(z)
    assert auto.auto_port and auto.port == 0 and auto.enabled
    assert c.groups.open_port(auto.id) == auto.port == 10810 and not auto.auto_port


def test_rename_and_remove_selected(two_subs):
    c, sub, a, x, y, z = two_subs
    g, g2 = c.groups.new(x), c.groups.new(y)
    assert c.groups.rename(g.id, "  ") == "введите название"
    assert c.groups.rename(g.id, " y ") == "группа «y» уже есть"
    assert c.groups.rename(g.id, " y2 ") == "" and g.name == "y2"
    assert c.groups.rename(g.id, "y2") == ""                    # своё же имя
    assert c.store.selected == g2.id
    c.groups.select("")                                         # выбора нет: клик ничего не меняет
    assert c.store.selected_group() is None and c.groups.connect(z) is None
    assert len(c.store.groups) == 2 and g.free.server_id == x.id and g2.free.server_id == y.id
    c.groups.select(g2.id)
    c.groups.remove(g2.id)                                      # выбранной становится первая оставшаяся
    assert c.store.selected == g.id
    c.groups.remove(g.id)
    assert c.store.selected == ""


def test_server_keeps_id_on_update(two_subs):
    """Подписка переименовала серверы и сменила транспорт: id прежние, ссылки группы и рабочий не меняются."""
    c, sub, a, x, y, z = two_subs
    g = c.groups.new(y)
    c.groups.add_pinned(g.id, x)
    new = "trojan://p@x.com:443?type=ws#x-new\ntrojan://p@x.com:444?type=ws#y-new\n"
    c.store.set_servers(sub.id, servers(new))
    x2, y2 = c.store.catalog.servers_in(sub.id)
    assert (x2.id, y2.id) == (x.id, y.id) and x2.raw != x.raw
    assert c.store.catalog.resolve(g) is y2 and [s.name for s in c.store.catalog.servers_of(g)] == ["x-new", "y-new"]
    assert g.working == y.id and g.free.name == "y-new"
    c.store.set_servers(sub.id, servers("trojan://p@x.com:445#z"))   # пропали оба, рабочий остаётся
    assert c.store.catalog.resolve(g) is y2 and y2.gone and c.store.catalog.find(g.pinned[0]) is None
    assert [s.name for s in c.store.catalog.servers_in(sub.id)] == ["z"]      # в списке подписки его нет
    s = saved(c)
    assert s.catalog.resolve(s.groups[0]).gone
    c.store.set_servers(sub.id, servers(new))                           # вернулся
    assert not c.store.catalog.resolve(g).gone and g.working == y.id
    assert [x.name for x in c.store.set_servers(sub.id, servers("trojan://p@x.com:445#z"))] == ["y-new"]
    g.working = ""
    c.store.set_servers(sub.id, servers("trojan://p@x.com:445#z"))   # не рабочий — больше не нужен
    assert c.store.catalog.find(g.free) is None
