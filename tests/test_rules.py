"""app/actions/rules.py и app/state/rules.py: порядок, проверка, объединение, включение правил."""
from app.state.models import GROUP, Rule
from app.state.rules import RuleList, app_key, folder_path, program_folder
from engine.routing.plan import BLOCK, DIRECT
from fakes import loaded, saved


def test_rules_order_and_duplicate(routed, tmp_path):
    """Адреса и сети — в порядке проверки и перед приложениями; «Выше» и «Ниже» — только среди своего вида."""
    c, _, _ = routed
    c.rules.save(Rule("app", ["x.exe"]))
    for name in "abcd":
        c.rules.save(Rule(name, domains=[f"{name}.com"]))
    assert [r.name for r in c.store.rules] == ["a", "b", "c", "d", "app"]
    a, b, _, d, app = c.store.rules
    c.rules.move_past(a.id, d.id)
    assert [r.name for r in c.store.rules] == ["b", "c", "d", "a", "app"]
    c.rules.move_past(a.id, b.id)
    c.rules.move_past(a.id, app.id)  # разного вида — на месте
    c.rules.move_past(a.id, a.id)
    assert [r.name for r in c.store.rules] == ["a", "b", "c", "d", "app"]
    c.rules.save(Rule("app2", ["y.exe"]))
    c.rules.move_past(c.store.rules[-1].id, app.id)  # среди приложений — тоже
    assert [r.name for r in c.store.rules] == ["a", "b", "c", "d", "app2", "app"]
    c.store.rules.remove(c.store.rules[-2])
    c.store.rules.remove(d)
    dup = c.rules.duplicate(c.store.rules[1].id)
    assert [r.name for r in c.store.rules] == ["a", "b", "b", "c", "app"] and dup.id != c.store.rules[1].id
    dup.domains.append("z.com")
    assert c.store.rules[1].domains == ["b.com"]

    s = loaded(tmp_path)
    assert [r.name for r in s.rules] == ["a", "b", "b", "c", "app"]


def test_rules_check(routed):
    """Ошибка в правиле — текст для окна правила, пусто — ошибок нет."""
    c, g, _ = routed
    assert c.rules.check(Rule(ports=[443, "8000-9000"], ip_cidr=["10.0.0.0/8"])) == ""
    assert "порт" in c.rules.check(Rule(ports=["99999"]))
    assert "IP" in c.rules.check(Rule(ip_cidr=["example.com"]))
    assert c.rules.check(Rule(action=GROUP, group_id="nope")) == "выберите группу"
    assert c.rules.check(Rule("", ["x.exe"], action=GROUP, group_id=g.id)) == ""
    assert "«Все остальные»" in c.rules.check(Rule(action=GROUP, group_id=g.id))  # без условий — весь трафик
    assert "не сочетаются" in c.rules.check(Rule("", ["x.exe"], domains=["x.com"]))
    assert c.rules.check(c.store.rules.others) == ""


def test_rules_add():
    """В конец своего вида; exe, у которого уже есть правило, остаётся в нём, опустевшее правило не добавляется."""
    rules = RuleList([Rule("web", domains=["a.com"]), Rule("x", ["a.exe"])])
    rules.add([Rule("", ["C:\\A\\A.exe", "b.exe"]), Rule("", ["b.exe"]), Rule("lan", ip_cidr=["10.0.0.0/8"])])
    assert [(r.name, r.processes) for r in rules] == [("web", []), ("lan", []), ("x", ["a.exe"]), ("", ["b.exe"])]


def test_rules_switch_group(routed):
    """Правило и группа включаются независимо: выключение всех правил группу не выключает (порт может быть нужен
    не только правилам), кнопка группы правил не меняет, включение правила группу не включает; правила выключенной
    группы пропускаются, как выключенные."""
    c, g, applied = routed

    def live() -> set[str]:
        return {r["id"] for r in applied[-1]["rules"]}

    a, b = Rule("", ["a.exe"], action=GROUP, group_id=g.id), Rule("", ["b.exe"], action=GROUP, group_id=g.id)
    c.rules.save(a)
    c.rules.save(b)
    c.rules.set_enabled(a.id, False)
    c.rules.set_enabled(b.id, False)
    assert g.enabled and g.port == 10808
    c.rules.set_enabled(a.id, True)
    assert live() == {a.id}
    c.groups.set_enabled(g.id, False)                           # правила выключенной группы пропускаются
    assert (g.enabled, a.enabled, b.enabled) == (False, True, False) and not live()
    c.groups.set_enabled(g.id, True)
    assert (g.enabled, a.enabled, b.enabled) == (True, True, False) and live() == {a.id}
    c.groups.set_enabled(g.id, False)
    c.rules.set_enabled(b.id, True)                             # группа остаётся выключенной
    assert (g.enabled, a.enabled, b.enabled) == (False, True, True) and not live()


def test_rules_merge_split(routed, tmp_path):
    """Объединяются только правила приложений с той же целью и включённостью; разгруппировка — на месте исходного."""
    c, _, _ = routed
    rules = c.store.rules
    for r in (Rule("", [], ports=[443]), Rule("", ["a.exe"]), Rule("", ["c.exe", "e.exe"]),
              Rule("", ["d.exe"], enabled=False), Rule("", ["b.exe"], action=BLOCK)):
        c.rules.save(r)
    site, a, cc, *_ = rules
    assert rules.mergeable(cc.id) == [a] and not rules.mergeable(site.id)
    assert not rules.mergeable(rules.others.id)
    a.children = True
    assert not rules.mergeable(cc.id)                            # флажок дочерних процессов разный
    cc.children = True
    assert rules.mergeable(cc.id) == [a]
    a.obey = True
    assert not rules.mergeable(cc.id)
    a.obey = False
    c.rules.merge(cc.id, {a.id, site.id})
    assert rules[1] is cc and cc.processes == ["c.exe", "e.exe", "a.exe"] and a not in rules and site in rules
    c.rules.split(cc.id)
    assert [r.processes for r in rules[1:4]] == [["c.exe"], ["e.exe"], ["a.exe"]]
    assert rules[1].id == cc.id and rules[2].action == cc.action and not rules[2].name
    assert not rules.split(rules[1].id)
    s = loaded(tmp_path)
    assert [r.processes for r in s.rules][1:4] == [["c.exe"], ["e.exe"], ["a.exe"]]


def test_new_app_rule_takes_exes(two_subs):
    """«+» группы — новое правило приложений в конце: его exe уходят из других правил, опустевшие удаляются."""
    c, sub, a, x, y, z = two_subs
    g = c.groups.new(x)
    c.rules.save(Rule("tg", ["C:\\Apps\\Telegram.exe"], enabled=False))
    c.rules.save(Rule("chat", ["slack.exe", "zoom.exe"]))
    c.rules.save(Rule("web", domains=["zoom.us"]))
    web, tg, chat = c.store.rules
    c.apps.move_to_server({chat.id: []}, y)
    new = Rule("", ["telegram.exe", "zoom.exe"], action=GROUP, group_id=g.id)
    c.rules.save(new)
    assert c.store.rules == [web, chat, new] and chat.processes == ["slack.exe"]
    assert c.store.rules.bindings() == {"slack.exe": chat.group_id, "telegram.exe": g.id, "zoom.exe": g.id}
    assert c.store.apps["telegram.exe"] == "C:\\Apps\\Telegram.exe"
    steam = Rule("", ["steam.exe", "slack.exe"], action=GROUP, group_id=g.id)
    c.rules.save(steam)                                          # chat опустело — удалено, его группа y тоже
    assert c.store.rules == [web, new, steam] and c.store.server_group(y) is None
    assert c.store.rules.apps_in(g) == [new, steam]


def test_rules_from_connections(two_subs):
    """«Соединения»: своё правило приложения (app_rule) и правило для хоста — первым (add_site_first)."""
    c, sub, a, x, y, z = two_subs
    c.rules.save(Rule("web", domains=["example.com"]))
    c.rules.save(Rule("tg", ["telegram.exe"], action=BLOCK, enabled=False))
    web, tg = c.store.rules
    own = c.store.rules.own
    assert own("firefox.exe") is None and own("TELEGRAM.exe") is tg and own("x.exe") is None
    assert c.rules.app_rule("telegram.exe") is tg and tg.enabled and tg.action == BLOCK
    ff = c.rules.app_rule("firefox.exe", "C:\\Apps\\firefox.exe")
    assert c.store.rules == [web, tg, ff] and ff.action == DIRECT and c.store.apps["firefox.exe"]
    c.apps.move_to_server({ff.id: []}, y)
    host = Rule("", domains=["claude.ai"], action=DIRECT)
    c.rules.add_site_first(host)
    other = Rule("", ip_cidr=["1.2.3.4/32"], action=BLOCK)
    c.rules.add_site_first(other)
    assert c.store.rules == [other, host, web, tg, ff]
    s = saved(c)
    assert [r.id for r in s.rules] == [other.id, host.id, web.id, tg.id, ff.id]
    assert s.rules[4].group_id == c.store.server_group(y).id and s.rules[3].enabled


def test_bound_apps(two_subs):
    """Привязка приложения к группе — первое включённое правило приложения с действием «группа»; пути exe
    правил — в известных приложениях."""
    c, sub, a, x, y, z = two_subs
    g, h = c.groups.new(x), c.groups.new(y)
    c.rules.save(Rule("off", ["skype.exe"], action=GROUP, group_id=h.id, enabled=False))
    c.rules.save(Rule("chat", ["slack.exe", "C:\\Apps\\Zoom.exe"], action=GROUP, group_id=h.id))
    c.rules.save(Rule("web", ["firefox.exe"], action=GROUP, group_id=g.id))
    c.rules.save(Rule("direct", ["curl.exe"]))
    off, chat, web, direct = c.store.rules
    assert c.store.rules.bindings() == {"slack.exe": h.id, "zoom.exe": h.id, "firefox.exe": g.id}
    assert c.store.rules.apps_of(h.id) == ["slack.exe", "zoom.exe"] and c.store.rules.apps_of(g.id) == ["firefox.exe"]
    assert c.store.apps["zoom.exe"] == "C:\\Apps\\Zoom.exe" and c.store.apps["skype.exe"] == ""
    s = saved(c)
    assert s.apps["zoom.exe"] == "C:\\Apps\\Zoom.exe"


def test_folder_keys():
    """Папка сравнивается по всему пути, exe — по имени; разделители папки приводятся к одному виду."""
    assert app_key("D:\\Games\\") == "d:\\games\\" and app_key("D:\\Games\\X.exe") == "x.exe"
    assert app_key("D:\\") == "d:\\" and app_key("\\\\srv\\share\\") == "\\\\srv\\share\\"
    assert folder_path("D:\\Games") == folder_path("D:\\\\Games\\\\") == folder_path("D:\\Games/") == "D:\\Games\\"
    assert folder_path("D:\\") == "D:\\" and folder_path("/opt/games") == "/opt/games/"


def test_program_folder():
    """Папка с версией в имени меняется при обновлении: правило — на папку над ней, кроме диска и общих папок."""
    for path, folder in {
        "D:\\Games\\x.exe": "D:\\Games\\",
        "D:\\x.exe": "D:\\",
        "/opt/app/x": "/opt/app/",
        "C:\\Users\\u\\AppData\\Local\\Discord\\app-1.0.9175\\Discord.exe": "C:\\Users\\u\\AppData\\Local\\Discord\\",
        "D:\\App\\v2.1-beta\\plugin\\3.4\\x.exe": "D:\\App\\",
        "D:\\Half-Life 2\\x.exe": "D:\\Half-Life 2\\",
        "D:\\2048\\x.exe": "D:\\2048\\",
        "D:\\1.2\\x.exe": "D:\\1.2\\",
        "C:\\Program Files\\1.2\\bin\\x.exe": "C:\\Program Files\\1.2\\bin\\",
        "C:\\Program Files\\WindowsApps\\Tg_5.1.0.0_x64__abc\\Tg.exe": "",
        "x.exe": "",
        "": "",
    }.items():
        assert program_folder(path) == folder, path


def test_folder_rules(routed, tmp_path):
    """Одноимённые папки в разных местах — в разных правилах; та же папка в другом регистре переходит в новое."""
    c, g, applied = routed
    c.rules.save(Rule("a", ["D:\\Games\\", "games.exe"]))
    c.rules.save(Rule("b", ["E:\\Games\\"], action=GROUP, group_id=g.id))
    c.rules.save(Rule("c", ["C:\\"]))
    c.rules.save(Rule("d", ["D:\\"]))
    rules = c.store.rules
    assert [(r.name, r.processes) for r in rules] == [
        ("a", ["D:\\Games\\", "games.exe"]), ("b", ["E:\\Games\\"]), ("c", ["C:\\"]), ("d", ["D:\\"])]
    assert applied[-1]["rules"][0]["apps"] == ["D:\\Games\\", "games.exe"]
    assert rules.bindings() == {"e:\\games\\": g.id}
    assert set(c.store.apps) == {"games.exe"}                    # папка — не приложение: значка у неё нет
    c.rules.save(Rule("e", ["d:\\games\\"]))
    assert [(r.name, r.processes) for r in rules][0] == ("a", ["games.exe"])
    assert loaded(tmp_path).rules[-1].processes == ["d:\\games\\"]
    rules.add([Rule("f", ["D:\\GAMES\\", "F:\\Games\\"])])       # как из архива: занятая папка остаётся в своём
    assert rules[-1].processes == ["F:\\Games\\"]


def test_folder_needs_full_path(routed):
    c, _, _ = routed
    assert c.rules.check(Rule("", ["D:\\Games\\", "x.exe"])) == ""
    for bad in ("Games\\", "D:Games\\", "%APPDATA%\\Games\\", "\\Games\\"):
        assert bad in c.rules.check(Rule("", ["x.exe", bad]))
