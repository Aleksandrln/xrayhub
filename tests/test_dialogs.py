"""gui/dialogs/ и gui/procs.py: окно правила, окно подписки, список процессов."""
from types import SimpleNamespace

from app.state.models import GROUP, Rule
from app.state.store import Store
from common.texts import T
from engine.routing.plan import BLOCK
from gui import procs
from gui.dialogs import layer as dialogs
from gui.dialogs import rule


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
                                 ("", ""), ("Повтор", "D:\\Games\\\nD:\\\\Games\\\nC:\\x.exe\nx.exe\nX.EXE")]:
        rule.RuleDialog._on_ok(page, Rule(), saved.append)
    assert created == ["Claude, steam", "Игры", "", "Повтор"]
    assert saved[-1].processes == ["D:\\Games\\", "C:\\x.exe", "x.exe"]
    assert all(r.action == GROUP and r.group_id == "g" and not r.children and r.obey for r in saved)


def test_rule_dialog_folder(tmp_path):
    """Существующая папка из поля — настоящим путём и с разделителем на конце, прочие строки — как введены."""
    (tmp_path / "games").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "games", target_is_directory=True)
    (tmp_path / "x.exe").touch()
    for line, saved in {"games": "games", "D:\\\\Games\\": "D:\\Games\\", f"{tmp_path}/x.exe": f"{tmp_path}/x.exe",
                        f"{tmp_path}/games": f"{tmp_path}/games/", f"{tmp_path}/link": f"{tmp_path}/games/",
                        f"{tmp_path}/link/": f"{tmp_path}/games/", f"{tmp_path}/none/": f"{tmp_path}/none/"}.items():
        assert rule._folder_line(line) == saved
    assert rule._apps_title(["D:\\Games\\", "D:\\", "Steam.exe"]) == "Games, Steam"


def test_rule_dialog_taken(tmp_path):
    """Приложение из другого правила, включённого или нет, — строка под полем; из этого же правила — нет."""
    store, t = Store(tmp_path), T.rule_dialog
    one, two = Rule(processes=["on.exe"]), Rule("Пара", ["a.exe", "D:\\Games\\"], action=BLOCK)
    off, off_two = Rule(processes=["off.exe"], enabled=False), Rule("Старое", ["b.exe", "c.exe"], enabled=False)
    mine = Rule(processes=["mine.exe"])
    store.rules.extend([one, two, off, off_two, mine])
    procs_text = "\n".join(["mine.exe", "new.exe", "C:\\X\\ON.exe", "d:\\games", "off.exe", "b.exe", "B.exe"])
    page = SimpleNamespace(_win=SimpleNamespace(ctrl=SimpleNamespace(store=store)), _rule_id=mine.id,
                           _g=SimpleNamespace(procs=procs_text))
    direct, block = T.rules.direct, T.rules.block
    assert rule.RuleDialog._taken(page).splitlines() == [
        t.app_taken.format(exe="on.exe", target=direct),
        t.app_taken_rule.format(exe="d:\\games\\", target=block, rule="Пара"),
        t.app_taken_off.format(exe="off.exe", target=direct),
        t.app_taken_off_rule.format(exe="b.exe", target=direct, rule="Старое")]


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
