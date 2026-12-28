"""gui/pages/groups/: поиск, меню и выбор приложений."""
from types import SimpleNamespace

from app.state.models import GROUP, OTHERS, Group, Ref, Rule
from app.state.store import Store
from common.texts import T
from engine.routing.plan import BLOCK, DIRECT
from gui.kit import menu
from gui.pages.groups import apps, panel, shared
from gui.present import apps_text


def test_group_search(tmp_path):
    store = Store(tmp_path)
    g = Group("Браузер", port=12334, pinned=[Ref("s", "x", name="🇵🇱 Poland")])
    store.groups.append(g)
    store.rules.append(Rule("r", ["/opt/Zoom.exe"], action=GROUP, group_id=g.id))
    ctrl = SimpleNamespace(store=store)
    assert all(panel._found(ctrl, q) == [g] for q in ("", "браузер", "233", "poland", "zoom"))
    assert panel._found(ctrl, "ssh") == []


def test_save_rule_toast(two_subs):
    """Сохранённое правило забрало приложения — тост, откуда, и «Вернуть»; не забрало — о выключенной группе."""
    c, _, a, *_ = two_subs
    toasts, t = [], T.rules
    win = SimpleNamespace(ctrl=c, toast=lambda text, tone, action=None: toasts.append((text, action and action[0])))
    g = c.groups.new(a, "Игры")
    shared.save_rule(win, Rule(processes=["D:\\Games\\"], action=GROUP, group_id=g.id))
    shared.save_rule(win, Rule("Пять", ["a.exe", "b.exe", "c.exe", "d.exe", "e.exe"]))
    assert toasts == []
    c.groups.set_enabled(g.id, False)
    off = t.group_off.format(group="Игры")
    shared.save_rule(win, Rule("x", ["x.exe"], action=GROUP, group_id=g.id))
    shared.save_rule(win, Rule(processes=["d:\\games", "a.exe"], action=GROUP, group_id=g.id))
    shared.save_rule(win, Rule(processes=["b.exe", "c.exe", "d.exe", "e.exe"]))
    assert toasts == [
        (off, t.group_on),
        (" · ".join([t.taken_gone.format(apps="Games\\"), t.taken.format(apps="a.exe", rule="Пять"), off]),
         T.section.revert),
        (t.taken.format(apps=apps_text(4), rule="Пять"), T.section.revert)]


def test_others_chip_menu(tmp_path):
    """Меню чипа «Все остальные»: без «Выключить правило», с «Напрямую» и «Блокировать»."""
    store = Store(tmp_path)
    g = Group("g", port=10808)
    store.groups.append(g)
    store.rules.others.action, store.rules.others.group_id = GROUP, g.id
    routed = []
    page = SimpleNamespace(_win=SimpleNamespace(ctrl=SimpleNamespace(store=store)), _on_others=routed.append,
                           _move_item=lambda *a: menu.Item(T.groups.to_group, []))
    items = [i for i in apps.Apps._app_items(page, g.id, OTHERS) if i != "-"]
    assert [i.text for i in items] == [T.groups.to_group, T.rules.direct, T.rules.block, T.groups.select_many]
    items[1].action()
    items[2].action()
    assert routed == [DIRECT, BLOCK]


def test_pick_exes(tmp_path):
    """Режим выбора: exe правила нескольких отмечаются по одному, подложка — все сразу; в перенос идут отмеченные."""
    store = Store(tmp_path)
    g = Group("g", port=10808)
    store.groups.append(g)
    ide = Rule(processes=["a.exe", "b.exe"], action=GROUP, group_id=g.id)
    one = Rule(processes=["c.exe"], action=GROUP, group_id=g.id)
    store.rules[:] = [ide, one]
    moves = []
    win = SimpleNamespace(ctrl=SimpleNamespace(store=store), groups=SimpleNamespace(refresh=lambda: None),
                          menu=lambda items: None)
    page = SimpleNamespace(_win=win, _picked=set(), _move_item=lambda picks, skip: moves.append(picks))

    def picked(*clicks: tuple[str, str]) -> dict:
        for click in clicks:
            apps.Apps._on_pick_app(page, *click)
        apps.Apps._on_select_move(page)
        return moves[-1]
    assert picked((ide.id, "b.exe"), (one.id, "")) == {ide.id: ["b.exe"], one.id: ["c.exe"]}
    assert picked((ide.id, ""), (one.id, "")) == {ide.id: ["a.exe", "b.exe"]}      # отмечено не всё — отметить всё
    assert picked((ide.id, "a.exe")) == {ide.id: ["b.exe"]}
    ide.processes = ["a.exe"]                                                      # exe ушёл из правила — отметка снята
    assert apps.Apps.picked(page, [g]) == set()
