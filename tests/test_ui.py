"""gui/kit/ui.py: пакет обновлений, модель строк, компиляция разметки, полнота строк моделей (дисплей не нужен)."""
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

import slint

from app.state.models import GROUP, OTHERS, Group, Ref, Rule, Settings
from app.state.store import Store
from common import texts
from common.texts import T
from engine.routing.plan import BLOCK, DIRECT
from gui import procs
from gui.dialogs import layer as dialogs
from gui.dialogs import rule
from gui.kit import menu, ui
from gui.kit.theme import GREEN, RED, YELLOW
from gui.pages import connections, log, servers, settings
from gui.pages.groups import apps, panel

_APP = Path(__file__).resolve().parent.parent / "gui" / "ui" / "app.slint"
_VERSIONS = "xray 1.0"   # строка версий из заглушки Controller.check_cores


class _Rows(ui.Rows):
    """Rows, записывающая уведомления интерфейса."""

    def __init__(self) -> None:
        super().__init__()
        self.log = []

    def notify_row_changed(self, row: int) -> None:
        self.log.append(("changed", row))

    def notify_row_added(self, row: int, count: int) -> None:
        self.log.append(("added", row, count))

    def notify_row_removed(self, row: int, count: int) -> None:
        self.log.append(("removed", row, count))


def test_batch_merges_same_calls():
    done, errors = [], []
    batch = ui.Batch(errors.append)
    batch.add(done.append, 1)
    batch.add(done.append, 2)
    batch.add(done.append, 1)
    batch.flush()
    assert done == [1, 2]
    batch.flush()
    assert done == [1, 2] and not errors


def test_batch_error_does_not_stop_others():
    done, errors = [], []
    batch = ui.Batch(errors.append)
    batch.add(lambda: 1 / 0)
    batch.add(done.append, 1)
    batch.flush()
    assert done == [1] and len(errors) == 1 and isinstance(errors[0], ZeroDivisionError)


def test_rows_notify_only_changes():
    rows = _Rows()
    rows.show([{"a": 1}, {"a": 2}])
    assert rows.log == [("added", 0, 2)]
    rows.log.clear()
    rows.show([{"a": 1}, {"a": 3}, {"a": 4}])
    assert rows.log == [("changed", 1), ("added", 2, 1)]
    rows.log.clear()
    rows.show([{"a": 1}])
    assert rows.log == [("removed", 1, 2)]
    rows.log.clear()
    rows.put(0, {"a": 1})
    assert rows.log == []
    rows.show([{"a": 1}, {"a": 2}, {"a": 3}])
    rows.log.clear()
    rows.drop(1)
    assert rows.log == [("removed", 1, 1)] and rows.items == [{"a": 1}, {"a": 3}]


def test_rows_nested_lists_become_models():
    rows = _Rows()
    rows.show([{"members": [{"x": 1}]}, [{"text": "a"}]])
    assert isinstance(rows.row_data(0)["members"], slint.ListModel)
    assert isinstance(rows.row_data(1), slint.ListModel)
    assert rows.items[0] == {"members": [{"x": 1}]}  # для сравнения хранятся как есть


def test_rows_out_of_range():
    """IndexError — для Slint «строки нет»; None стал бы её значением и аварийно завершил бы процесс."""
    rows = _Rows()
    rows.show(["a"])
    rows.show([])
    with pytest.raises(IndexError):
        rows.row_data(0)


def test_markup_compiles_once():
    module = ui.load(_APP)
    assert ui.load(_APP) is module
    assert hasattr(module, "MainWindow")


def _fields(struct: str) -> set[str]:
    """Поля структуры разметки; Python видит «-» в именах как «_»."""
    return {k.replace("-", "_") for k, _ in getattr(ui.load(_APP), struct)()}


def test_rows_have_all_struct_fields():
    """Строки разных видов (kind) в одной модели: ListView переиспользует строку, и привязка ветки прежнего вида
    по отсутствующему полю — паника Slint «binding was of the wrong type»."""
    assert set(connections._conn_row()) == _fields("ConnRow")
    assert set(servers._row()) == _fields("ServerRow")
    rows, _ = menu._build_rows([menu.Item("a", lambda: None), "-", menu.Label("b"), ("c",),
                                menu.Fold("e", lambda: None, "1", False)])
    assert all(set(r) == _fields("ListRow") for r in rows)


def test_inputs_only_through_wrappers():
    """Поля ввода — только в theme.slint: обёртки TextLine/TextBox/InlineLine держат Ctrl+C/V/X при кириллице.
    Исключение — скрытый TextInput буфера обмена в app.slint."""
    used = {p.name: re.findall(r"\b(?:LineEdit|TextEdit|TextInput)\b", p.read_text(encoding="utf-8"))
            for p in _APP.parent.glob("*.slint") if p.name != "theme.slint"}
    assert {k: v for k, v in used.items() if v} == {"app.slint": ["TextInput"]}


def test_hints_only_through_tip():
    """Подсказку показывает только Tip (HintArea, MenuArea) в theme.slint: он убирает её и после удаления элемента."""
    shown = {p.name for p in _APP.parent.glob("*.slint")
             if re.search(r'\bHint\.text = (?!"";)', p.read_text(encoding="utf-8"))}
    assert shown == {"theme.slint"}


def test_group_search(tmp_path):
    store = Store(tmp_path)
    g = Group("Браузер", port=12334, pinned=[Ref("s", "x", name="🇵🇱 Poland")])
    store.groups.append(g)
    store.rules.append(Rule("r", ["/opt/Zoom.exe"], action=GROUP, group_id=g.id))
    ctrl = SimpleNamespace(store=store)
    assert all(panel._found(ctrl, q) == [g] for q in ("", "браузер", "233", "poland", "zoom"))
    assert panel._found(ctrl, "ssh") == []


def test_procs_snapshot_in_background(tmp_path, monkeypatch):
    """Процессы и сведения exe — в work (фон), список — в then; сведения exe читаются один раз на путь."""
    read = []
    monkeypatch.setattr(procs.processes, "running", lambda: [("App.exe", "/apps/app.exe")])
    monkeypatch.setattr(procs.winapi, "exe_info", lambda path: read.append(path) or ("App", None))
    monkeypatch.setattr(procs, "_info", {})
    store = Store(tmp_path)
    store.rules.append(Rule("r", ["/opt/zoom.exe"], action=GROUP, group_id="g"))
    store.remember_apps()
    jobs = []
    win = SimpleNamespace(ctrl=SimpleNamespace(store=store), background=lambda work, then: jobs.append((work, then)))
    got = []
    procs.snapshot(win, got.append)
    assert not read and not got
    work, then = jobs.pop()
    then(work())
    (shown,) = got
    assert [(p.exe, p.path, p.title, p.running) for p in shown] == [
        ("app.exe", "/apps/app.exe", "App", True), ("zoom.exe", "/opt/zoom.exe", "App", False)]
    procs.snapshot(win, got.append)
    work, then = jobs.pop()
    then(work())
    assert sorted(read) == ["/apps/app.exe", "/opt/zoom.exe"]


def test_settings_check_in_background():
    """Сохранение: настройки применяются сразу, `xray version` — в work (фон), тост — в then."""
    calls, jobs, toasts = [], [], []
    store = SimpleNamespace(settings=Settings())
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new),
                           check_cores=lambda: calls.append(store.settings.xray_path) or (True, _VERSIONS, ""))
    win = SimpleNamespace(ui=SimpleNamespace(Prefs=SimpleNamespace()), ctrl=ctrl, bind=lambda *a, **kw: None,
                          background=lambda work, then: jobs.append((work, then)),
                          toast=lambda *a: toasts.append(a))
    page = settings.SettingsPage(win)
    win.ui.Prefs.xray = " /x/xray.exe "
    page._on_save()
    assert store.settings.xray_path == "/x/xray.exe" and not calls and not toasts
    work, then = jobs.pop()
    then(work())
    assert calls == ["/x/xray.exe"] and toasts == [(T.settings.saved.format(version=_VERSIONS), GREEN)]
    then((True, _VERSIONS, "warn"))
    assert toasts[-1] == (T.settings.saved.format(version="warn"), YELLOW)


def _log_page(monkeypatch):
    monkeypatch.setattr(log.applog, "write", lambda text: None)
    ui = SimpleNamespace(Log=SimpleNamespace(level="all", source="all", search=""))
    copied = []
    page = log.LogPage(SimpleNamespace(ui=ui, bind=lambda *a, **kw: None, later=lambda *a: None,
                                       on_copy=copied.append))
    return page, ui.Log, copied


@pytest.mark.parametrize("text, level", [
    ("[xray] [Info] [87] proxy/vless/inbound: firstLen = 2282", "info"),
    ("[xray :10808] [Warning] [1] core: x", "warning"),
    ("[xray] [Error] x", "error"),
    ("[xray] [Debug] x", "all"),
    ("[xray] from 1.1.1.1 accepted tcp:error.com:443", "info"),
    ("[xray] Failed to start: main: x", "error"),
    ("[sing-box] INFO [23 0ms] router: found process path: C:\\ERROR\\x.exe", "info"),
    ("[sing-box] WARN x", "warning"),
    ("[sing-box] FATAL x", "error"),
])
def test_log_level(text, level):
    assert log._level(text) == log._THRESHOLDS[level]


def test_log_level_of_own_messages():
    """Пометка уровня в текстах XrayHub — одна во всех языках."""
    try:
        for lang in texts.LANGS:
            texts.use(lang)
            assert log._level(T.app.log_error + "x") == log._level(T.singbox.helper_crash) == log._ERROR
            assert log._level(T.xray.front_failed_log) == log._level(T.xray.server_rejected_log) == log._ERROR
            assert {log._level(t) for t in (T.subs.gone, T.subs.insecure, T.xray.retry, T.singbox.retry)} \
                == {log._WARNING}
            assert log._level(T.app.log_file) == log._level(T.subs.pinned) == log._INFO
    finally:
        texts.use("ru")


def test_log_filter(monkeypatch):
    """Уровень — выбранный и важнее, источник и поиск действуют вместе, строки одного сообщения — тоже; копируются
    показанные строки."""
    page, ui, copied = _log_page(monkeypatch)
    for text in ("[xray] [Info] a.com", "[xray :1080] [Warning] a.com", "[sing-box] ERROR b.com\nподробности",
                 "[xrayhub] c"):
        page.append(text)

    def shown(level="all", source="all", search=""):
        ui.level, ui.source, ui.search = level, source, search
        page._on_filter()
        return [r["text"].split(" ", 1)[-1] for r in page._rows.items]
    warning, error = "[xray :1080] [Warning] a.com", "[sing-box] ERROR b.com"
    assert len(shown()) == 5
    assert shown("warning") == [warning, error, "подробности"]
    assert shown(source="xray", search=" A.COM ") == ["[xray] [Info] a.com", warning]
    assert shown(source="app") == ["[xrayhub] c"]
    assert shown("error", "sing-box") == [error, "подробности"]
    page.append("[sing-box] INFO скрыта")
    page.append("[sing-box] ERROR ещё")
    assert [r["tone"] for r in page._rows.items] == [RED] * 3
    page._on_copy()
    assert copied[0].count("\n") == 2 and "скрыта" not in copied[0]
    page._on_clear()
    assert not page._rows.items and not shown()


def test_log_limit_with_filter(monkeypatch):
    """Предел — отдельно у предупреждений с ошибками и у остальных строк: частые «Info» не вытесняют ошибки, порядок
    строк прежний. Скрытые фильтром старые строки тоже уходят."""
    monkeypatch.setattr(log, "_LOG_LIMIT", 2)
    page, ui, _ = _log_page(monkeypatch)

    def add(marks):
        for mark in marks:
            page.append(f"[sing-box] {mark}")

    def shown():
        return [r["text"].split("] ")[1] for r in page._rows.items]
    add(["INFO 1", "ERROR 2", "INFO 3", "INFO 4", "INFO 5"])
    assert shown() == ["ERROR 2", "INFO 4", "INFO 5"]
    add(["WARN 6", "ERROR 7"])
    assert shown() == ["INFO 4", "INFO 5", "WARN 6", "ERROR 7"]
    ui.level = "error"
    page._on_filter()
    add(["INFO 8", "ERROR 9"])   # уходят скрытые INFO 4 и WARN 6
    assert shown() == ["ERROR 7", "ERROR 9"]
    ui.level = "all"
    page._on_filter()
    assert shown() == ["INFO 5", "ERROR 7", "INFO 8", "ERROR 9"]
    page._on_clear()
    add(["INFO 1", "INFO 2"])
    assert shown() == ["INFO 1", "INFO 2"]


def test_settings_router_version(monkeypatch):
    """Подсказка «sing-box»: версия роутера — в фоне при открытии страницы; ошибка — её текст и новая попытка при
    следующем открытии, узнанная версия — без повторного запуска."""
    answers = [(False, "не запускается"), (True, "sb-router, sing-box v1.14.2")]
    monkeypatch.setattr(settings.exes, "check_router", lambda path: answers.pop(0))
    ctrl = SimpleNamespace(store=SimpleNamespace(settings=Settings()), tun=SimpleNamespace(exe="/x/sb-router"))
    win = SimpleNamespace(ui=SimpleNamespace(Prefs=SimpleNamespace()), ctrl=ctrl, bind=lambda *a, **kw: None,
                          background=lambda work, then: then(work()))
    page = settings.SettingsPage(win)
    assert len(answers) == 2 and win.ui.Prefs.router_note == T.settings.router_note.format(version="…")
    page.check_router()
    assert win.ui.Prefs.router_note == "не запускается"
    page.check_router()
    page.check_router()
    assert not answers and win.ui.Prefs.router_note == T.settings.router_note.format(version="1.14.2")


@pytest.mark.parametrize("button", ["_on_apply_language", "_on_save"])
def test_language_applied_at_once(button):
    """Галочка у «Язык» и «Сохранить»: язык сохраняется, тексты, окно и причины сбоя ядер (sync) — сразу на нём."""
    store = SimpleNamespace(settings=Settings(language="ru"))
    redraws = []
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new),
                           set_language=lambda lang: setattr(store, "settings", replace(store.settings, language=lang)),
                           sync=lambda: redraws.append("sync"), check_cores=None)
    win = SimpleNamespace(ui=SimpleNamespace(Prefs=SimpleNamespace()), ctrl=ctrl, bind=lambda *a, **kw: None,
                          background=lambda work, then: None, retranslate=lambda: redraws.append(T.settings.language))
    page = settings.SettingsPage(win)
    p = win.ui.Prefs
    getattr(page, button)()
    assert not redraws                                         # язык не менялся
    p.language = page._langs.index("en")
    try:
        getattr(page, button)()
        assert store.settings.language == "en" and p.saved_language == p.language and redraws == ["Language", "sync"]
        assert p.languages.row_data(0).startswith("System default")
    finally:
        texts.use("ru")


def test_servers_sort_by_source_and_ping():
    """«Подписка» — по названию подписки, внутри подписки её порядок; «-» — по убыванию;
    по пингу неответившие в конце при любом направлении."""
    names = {"a": "Durev VPN", "b": "atlanta VPN"}
    catalog = SimpleNamespace(subscription=lambda sid: SimpleNamespace(name=names[sid]))
    view = SimpleNamespace(alive=False, sort="source")
    pings = {"1": 50, "2": -1, "4": 200}
    page = SimpleNamespace(_filter="", _win=SimpleNamespace(ctrl=SimpleNamespace(
        store=SimpleNamespace(view=view, catalog=catalog), pings=SimpleNamespace(ms=pings))))
    found = [SimpleNamespace(id=n, name=n, source=sid) for n, sid in [("1", "a"), ("2", "b"), ("3", "a"), ("4", "b")]]
    order = {}
    for view.sort in ("source", "-source", "ping", "-ping"):
        order[view.sort] = [s.name for s in servers.ServersPage._shown(page, found)]
    assert order == {"source": ["2", "4", "1", "3"], "-source": ["1", "3", "2", "4"],
                     "ping": ["1", "4", "2", "3"], "-ping": ["4", "1", "2", "3"]}


def test_servers_plans_without_servers(monkeypatch):
    """Подписка без серверов в любой группировке — своим разделом в конце, с кнопками подписки."""
    monkeypatch.setattr(servers, "source_title", lambda ctrl, sid: sid)
    srv = SimpleNamespace(id="1", name="n", label="VLESS", source="a")
    content = {"a": [srv], "b": []}
    catalog = SimpleNamespace(sources=lambda: list(content), servers_in=lambda sid: content[sid])
    store = SimpleNamespace(view=SimpleNamespace(grouping=""), catalog=catalog)
    page = SimpleNamespace(_win=SimpleNamespace(ctrl=SimpleNamespace(store=store)))
    for store.view.grouping in ("none", "country", "proto"):
        plans = servers.ServersPage._plans(page)
        assert [p.servers for p in plans] == [[srv], []] and (plans[-1].sub_id, plans[-1].head) == ("b", True)
    content["a"] = []
    store.view.grouping = "none"
    assert [p.sub_id for p in servers.ServersPage._plans(page)] == ["a", "b"]


def test_servers_sort_click_cycle():
    """Клики по колонке: по возрастанию, по убыванию, исходный порядок; другая колонка — сразу по возрастанию."""
    store = SimpleNamespace(view=SimpleNamespace(sort=""))

    def set_view(sort):
        store.view.sort = sort
        return store.view
    ui = SimpleNamespace(Servers=SimpleNamespace(sort=""))
    page = SimpleNamespace(_win=SimpleNamespace(ctrl=SimpleNamespace(store=store, set_view=set_view), ui=ui),
                           rebuild=lambda: None)
    seen = []
    for key in ("source", "source", "source", "name", "ping"):
        servers.ServersPage._on_sort(page, key)
        seen.append(ui.Servers.sort)
    assert seen == ["source", "-source", "", "name", "ping"]


def test_rule_dialog_new_group_name():
    """«Новая группа…» в окне правила: имя — название правила, без него — приложения без .exe, без них — ""
    (имя сервера, server_group)."""
    created = []
    groups = SimpleNamespace(new=lambda server, name, auto_port: created.append(name) or SimpleNamespace(id="g"))
    ctrl = SimpleNamespace(rules=SimpleNamespace(check=lambda r: ""), groups=groups)
    layer = SimpleNamespace(close=lambda: None, error=created.append)
    page = SimpleNamespace(_win=SimpleNamespace(ctrl=ctrl), _layer=layer, _server=object(), _site=False,
                           _choice=(rule._NEW, ""))
    page._g = g = SimpleNamespace(ports="", domains="", ip="", rule_tun=True, rule_ports=False, rule_children=False,
                                  rule_over_parent=False)
    saved = []
    for g.rule_name, g.procs in [("", "C:\\Apps\\Claude.exe\n\"steam.exe\"\nclaude.exe"), (" Игры ", "steam.exe"),
                                 ("", "")]:
        rule.RuleDialog._on_ok(page, Rule(), saved.append)
    assert created == ["Claude, steam", "Игры", ""]
    assert all(r.action == GROUP and r.group_id == "g" and not r.children and r.obey for r in saved)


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


def test_subscription_dialog_server_link(tmp_path):
    """Новая подписка принимает и ссылку на сервер, правка подписки — только URL."""
    store = Store(tmp_path)
    subs, added, errors = [], [], []
    page = dialogs.Dialogs.__new__(dialogs.Dialogs)
    page._win = SimpleNamespace(ctrl=SimpleNamespace(store=store))
    page._g = g = SimpleNamespace(url="", sub_name="", ua="", hwid="")
    page.close, page.error = lambda: None, errors.append

    def ok(url: str, name: str = "", on_servers=added.extend) -> None:
        g.url, g.sub_name = url, name
        page._on_sub_ok(None, subs.append, on_servers)

    ok(" vless://u@h.com:443#a ")
    ok("vless://u@h.com:444#b", " Мой ")
    assert ([s.name for s in added], subs, errors) == (["a", "Мой"], [], [])
    ok("https://s.example.com/x")
    assert ([s.url for s in subs], len(added)) == (["https://s.example.com/x"], 2)

    store.add_manual(added)
    ok("vless://u@h.com:444#b")                       # уже добавлен
    ok("vless://u@h.com:443#a", on_servers=None)      # правка подписки
    ok("привет")
    assert errors == [T.sub_dialog.server_taken.format(name="Мой"), T.sub_dialog.url_error, T.sub_dialog.link_error]
    for bad in ("vless://u@h.com:99999", "vless://h.com", "happ://crypt4/abc", "foo://x"):
        ok(bad)
    assert len(errors) == 7 and all(errors) and len(added) == 2
