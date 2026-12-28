"""app/actions/apps.py: перенос приложений между группами и серверами, «Вернуть»."""
from dataclasses import replace

from app.actions.apps import MoveChange
from app.state.models import GROUP, OTHERS, Rule
from common import loopback
from engine.routing.plan import BLOCK, DIRECT


def test_server_groups(two_subs):
    """«Через» → сервер: группа только этого сервера, нет — новая с auto_port; она удаляется с последним правилом,
    пока порт не задан вручную."""
    c, sub, a, x, y, z = two_subs
    manual = c.groups.new(x)
    for name in ("tg", "discord", "steam"):
        c.rules.save(Rule(name, [f"{name}.exe"]))
    tg, discord, steam = c.store.rules
    c.apps.move_to_server({tg.id: []}, y)
    c.apps.move_to_server({discord.id: []}, y)
    gy = c.store.server_group(y)
    assert (gy.name, gy.pinned, gy.free.server_id, gy.working, gy.port, gy.enabled, gy.auto_port) == \
        ("y", [], y.id, y.id, 0, True, True)
    assert c.store.rules.of(gy) == [tg, discord] and c.store.selected_group() is manual  # выбор не меняется
    c.apps.move_to_server({steam.id: []}, x)                   # у x уже есть группа только из него — в неё
    assert c.store.rules.of(manual) == [steam] and len(c.store.groups) == 2
    c.rules.route_direct(tg.id, BLOCK)
    c.rules.route_direct(discord.id, BLOCK)                    # последнее правило ушло — группа удалена
    assert c.store.groups.get(gy.id) is None
    c.rules.remove(steam.id)                                   # группа без auto_port остаётся
    assert c.store.groups == [manual]

    c.apps.move_to_server({tg.id: []}, z)
    gz = c.store.server_group(z)
    assert c.groups.rename(gz.id, "Игры") == "" and gz.auto_port       # имя auto_port не снимает
    assert c.groups.set_port(gz.id, 10900) == "" and not gz.auto_port  # порт задан вручную — группа остаётся
    c.rules.route_direct(tg.id, DIRECT)
    assert c.store.groups.get(gz.id) is gz


def test_server_group_prefers_enabled(two_subs):
    """«Через» → сервер: из групп только этого сервера — включённая, иначе первая."""
    c, sub, a, x, y, z = two_subs
    first, second = c.groups.new(x), c.groups.new(x)
    assert c.store.groups[:2] == [second, first]
    c.groups.power(second, False)
    assert c.store.server_group(x) is first
    c.groups.power(first, False)
    assert c.store.server_group(x) is second


def test_move_to_server_swaps_own_group(two_subs):
    """«Через» → сервер из группы с auto_port одного сервера, где только это приложение: в ней меняется сервер, имя
    и порт остаются, и при готовой группе сервера; «Вернуть» возвращает сервер; в группе есть другие приложения —
    новая группа."""
    c, sub, a, x, y, z = two_subs
    for name in ("tg", "discord"):
        c.rules.save(Rule(name, [f"{name}.exe"]))
    tg, discord = c.store.rules
    c.apps.move_to_server({tg.id: []}, x)
    g = c.store.server_group(x)
    assert c.groups.rename(g.id, "Телеграм") == ""
    port = g.port
    change = c.apps.move_to_server({tg.id: []}, y)
    assert c.store.groups == [g] and tg.group_id == g.id
    assert (g.name, g.port, g.free.server_id, g.working, g.pinned) == ("Телеграм", port, y.id, y.id, [])
    c.apps.revert(change)
    assert (g.free.server_id, g.working, tg.group_id) == (x.id, x.id, g.id)
    c.apps.move_to_server({discord.id: []}, x)
    c.apps.move_to_server({tg.id: []}, z)
    assert g.free.server_id == x.id and tg.group_id == c.store.server_group(z).id != g.id
    gz = c.store.groups.get(tg.group_id)
    c.apps.move_to_server({tg.id: []}, x)                      # tg — один в gz, у x есть g: сервер меняется в gz
    assert (tg.group_id, gz.free.server_id, len(c.store.groups)) == (gz.id, x.id, 2)
    assert c.apps.move_to_server({tg.id: []}, x) is None


def test_move_apps(two_subs, monkeypatch):
    """Перенос приложений между группами и в группу сервера, удаление правила приложения, «Вернуть»: одно
    применение на перенос; опустевшая группа с auto_port удаляется, отмена её возвращает."""
    c, sub, a, x, y, z = two_subs
    manual = c.groups.new(a)
    for name in ("tg", "discord", "steam", "zoom"):
        c.rules.save(Rule(name, [f"{name}.exe"]))
    tg, discord, steam, zoom = c.store.rules
    c.apps.move_to_server({tg.id: [], discord.id: []}, x)
    c.apps.move_to_server({steam.id: []}, y)
    gx, gy = c.store.server_group(x), c.store.server_group(y)
    gx.port, gy.enabled = 10810, False                               # порт — у групп, созданных прежними версиями
    syncs = []
    monkeypatch.setattr(c._ops, "submit", lambda *a: syncs.append(1))   # sync

    assert c.apps.move_apps({steam.id: []}, gy.id) is None           # уже в цели — ничего
    change = c.apps.move_apps({tg.id: []}, gy.id)                # цель выключена — перенос разрешён, она не меняется
    assert c.store.rules.of(gy) == [tg, steam] and not gy.enabled
    assert c.store.rules.of(gx) == [discord] and len(syncs) == 1
    c.apps.revert(change)
    assert c.store.rules.of(gx) == [tg, discord] and c.store.rules.of(gy) == [steam]

    change = c.apps.move_apps({discord.id: [], tg.id: []}, manual.id)  # источник опустел и удалён
    assert c.store.groups.get(gx.id) is None and c.store.rules.of(manual) == [tg, discord] and len(syncs) == 3
    assert c.apps.revert(change) == []                               # вернулась с портом и сервером
    gx = c.store.groups.get(gx.id)
    assert (gx.port, c.store.catalog.resolve(gx), c.store.rules.of(gx)) == (10810, x, [tg, discord])
    assert c.store.groups == [gy, gx, manual]                       # новые — первыми, вернулась на своё место

    change = c.apps.move_apps({tg.id: [], discord.id: []}, manual.id)
    monkeypatch.setattr(loopback, "port_free", lambda port: port not in (10809, 10810))  # прежний порт занят
    (moved,) = c.apps.revert(change)
    gx = c.store.groups.get(gx.id)
    assert moved == (gx, 10810) and gx.port == 10811

    change = c.apps.move_to_server({steam.id: [], zoom.id: []}, z)   # новая группа z, gy опустела — удалена
    gz = c.store.server_group(z)
    assert c.store.rules.of(gz) == [steam, zoom] and c.store.groups.get(gy.id) is None and gz.enabled
    c.apps.revert(change)                                            # новая удалена, прежняя вернулась
    assert c.store.server_group(z) is None and c.store.rules.of(c.store.groups.get(gy.id)) == [steam]
    assert (zoom.action, zoom.group_id) == (DIRECT, "")
    assert c.apps.move_to_server({"nope": []}, z) is None and c.store.server_group(z) is None

    change = c.apps.remove_app(steam.id)                             # последнее приложение — группа удалена
    assert c.store.rules.get(steam.id) is None and c.store.groups.get(gy.id) is None
    c.apps.revert(change)                                            # правило и группа на прежних местах
    assert c.store.rules == [tg, discord, steam, zoom] and c.store.rules.of(c.store.groups.get(gy.id)) == [steam]
    assert c.apps.remove_app(OTHERS) is None and c.apps.remove_app(zoom.id) is None  # «Все остальные», не группа
    c.apps.move_apps({discord.id: []}, manual.id)
    change = c.apps.remove_app(discord.id)                           # группа без auto_port остаётся
    assert c.store.rules.get(discord.id) is None and c.store.groups.get(manual.id)
    c.apps.revert(change)
    assert c.store.rules.of(manual) == [discord]


def test_move_exe(two_subs):
    """Один exe правила нескольких — в своё правило в цели, с условиями исходного, на его месте; «Вернуть» —
    обратно в правило в прежнем порядке."""
    c, sub, a, x, y, z = two_subs
    g = c.groups.new(a)
    c.rules.save(Rule("moba", ["a.exe", "b.exe", "c.exe"], domains=["x.com"], enabled=False))
    (moba,) = c.store.rules
    change = c.apps.move_apps({moba.id: ["b.exe"]}, g.id)
    part, rest = c.store.rules
    assert rest is moba and moba.processes == ["a.exe", "c.exe"] and (moba.action, moba.group_id) == (DIRECT, "")
    assert (part.name, part.processes, part.domains, part.enabled) == ("", ["b.exe"], ["x.com"], False)
    assert (part.action, part.group_id) == (GROUP, g.id) and part.domains is not moba.domains
    c.apps.revert(change)
    assert c.store.rules == [moba] and moba.processes == ["a.exe", "b.exe", "c.exe"]
    assert c.apps.move_apps({moba.id: ["nope.exe"]}, g.id) is None
    c.apps.move_apps({moba.id: []}, g.id)                                # без exe — правило целиком
    assert c.store.rules.of(g) == [moba] and c.apps.move_apps({moba.id: ["a.exe"]}, g.id) is None             # уже там


def test_move_picked_exes(two_subs):
    """Часть exe нескольких правил одним переносом: отмеченные exe правила — вместе в новом правиле, полностью
    отмеченное переносится само; «Вернуть» собирает всё обратно. Часть exe своей группы не меняет её сервер."""
    c, sub, a, x, y, z = two_subs
    g = c.groups.new(a)
    c.rules.save(Rule("ide", ["a.exe", "b.exe", "c.exe"]))
    c.rules.save(Rule("web", ["d.exe", "e.exe"]))
    c.rules.save(Rule("two", ["f.exe", "g.exe"]))
    ide, web, two = c.store.rules
    c.apps.move_to_server({ide.id: []}, x)
    gx = c.store.groups.get(ide.group_id)
    picks = {ide.id: ["a.exe", "c.exe"], web.id: ["d.exe", "e.exe"], two.id: ["g.exe"]}
    change = c.apps.move_apps(picks, g.id)
    assert [r.processes for r in c.store.rules.of(g)] == [["a.exe", "c.exe"], ["d.exe", "e.exe"], ["g.exe"]]
    assert web in c.store.rules.of(g) and c.store.rules.of(gx) == [ide] and ide.processes == ["b.exe"]
    c.apps.revert(change)
    assert c.store.rules == [ide, web, two] and not c.store.rules.of(g)
    assert [len(r.processes) for r in c.store.rules] == [3, 2, 2] and c.store.rules.of(gx) == [ide]
    c.apps.move_to_server({ide.id: ["b.exe"]}, y)
    assert c.store.catalog.resolve(gx) is x and ide.group_id == gx.id and ide.processes == ["a.exe", "c.exe"]
    assert [r.processes for r in c.store.rules.of(c.store.server_group(y))] == [["b.exe"]]


def test_revert_keeps_edits(two_subs):
    """«Вернуть» после правок правил: добавленные exe остаются, занятые другим правилом не дублируются, без исходного
    правила отделённое остаётся на прежнем месте."""
    c, sub, a, x, y, z = two_subs
    g = c.groups.new(a)

    def moved() -> tuple[Rule, MoveChange]:
        c.store.rules.clear()
        c.rules.save(Rule("ide", ["a.exe", "b.exe", "c.exe"]))
        (ide,) = c.store.rules
        return ide, c.apps.move_apps({ide.id: ["a.exe", "b.exe"]}, g.id)

    def after(change: MoveChange) -> list[tuple[str, list[str], str]]:
        c.apps.revert(change)
        return [(r.name, r.processes, r.action) for r in c.store.rules]

    ide, change = moved()
    c.rules.save(replace(ide, processes=["new.exe", "c.exe"]))
    assert after(change) == [("ide", ["a.exe", "b.exe", "c.exe", "new.exe"], DIRECT)]
    ide, change = moved()
    c.rules.save(Rule("other", ["b.exe"]))
    assert after(change) == [("ide", ["a.exe", "c.exe"], DIRECT), ("other", ["b.exe"], DIRECT)]
    ide, change = moved()
    c.rules.remove(ide.id)
    assert after(change) == [("", ["a.exe", "b.exe"], DIRECT)]
    ide, change = moved()
    c.rules.save(replace(ide, processes=[], domains=["x.com"]))
    assert after(change) == [("ide", [], DIRECT), ("", ["a.exe", "b.exe"], DIRECT)]


def test_revert_claimed(two_subs):
    """«Вернуть» после сохранения правила, забравшего приложения: они — в прежних правилах, на своих местах и с группой,
    остальное в сохранённом остаётся."""
    c, sub, a, x, y, z = two_subs
    rules = c.store.rules

    def state() -> list[tuple[str, list[str], str]]:
        return [(r.name, r.processes, r.action) for r in rules]

    assert c.rules.save(Rule("one", ["D:\\Games\\"])) is None
    c.rules.save(Rule("two", ["a.exe", "b.exe", "c.exe"]))
    c.apps.move_to_server({rules[0].id: []}, y)
    (group,), was = c.store.groups, state()
    change = c.rules.save(Rule("new", ["d:\\games", "B.exe"], action=BLOCK))              # опустевшее новое
    assert state() == [("two", ["a.exe", "c.exe"], DIRECT), ("new", ["d:\\games", "B.exe"], BLOCK)]
    assert not c.store.groups                                                            # опустевшая группа
    assert c.apps.revert(change) == [] and state() == was and [g.id for g in c.store.groups] == [group.id]

    change = c.rules.save(Rule("new", ["d:\\games", "own.exe"], action=BLOCK))            # своё приложение остаётся
    c.apps.revert(change)
    assert state() == [*was, ("new", ["own.exe"], BLOCK)]
    new = rules[-1]
    change = c.rules.save(replace(new, processes=["a.exe"], action=DIRECT))              # опустевшее — в прежнем виде
    c.apps.revert(change)
    assert state() == [*was, ("new", ["own.exe"], BLOCK)]

    change = c.rules.save(Rule("last", ["a.exe", "b.exe"]))                              # b.exe уже в другом правиле
    c.rules.save(Rule("other", ["b.exe"]))
    c.apps.revert(change)
    assert [(n, p) for n, p, _ in state()[1:]] == [("two", ["a.exe", "c.exe"]), ("new", ["own.exe"]),
                                                   ("other", ["b.exe"])]
    change = c.rules.save(Rule("site", ["a.exe"]))                                       # забравшее стало адресным
    c.rules.save(replace(rules[-1], processes=[], domains=["x.com"]))
    before = state()
    c.apps.revert(change)
    assert state() == before


def test_move_gone_exe(two_subs):
    """Exe ушёл из правила, пока выбирали сервер: переносить нечего, новая группа не создаётся."""
    c, sub, a, x, y, z = two_subs
    c.rules.save(Rule("ide", ["a.exe", "b.exe"]))
    (ide,) = c.store.rules
    groups = list(c.store.groups)
    assert c.apps.move_to_server({ide.id: ["gone.exe"]}, x) is None and c.store.groups == groups
    assert ide.processes == ["a.exe", "b.exe"] and ide.action == DIRECT
