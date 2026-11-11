"""app/state/archive.py и app/actions/backup.py: архив настроек — запись, чтение, загрузка частей."""
import json
import zipfile
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.actions.backup import Backup
from app.state import archive
from app.state.catalog import MANUAL
from app.state.models import AUTO_GROUP, GROUP, Group, Ref, Rule, Subscription
from app.state.store import Store
from common.parser.models import Server


def _server(name: str, sub_id: str) -> Server:
    return Server(name, "vless", f"{name}.example", 443, f"vless://{name}", source=sub_id)


def _store(tmp_path, name: str = "a") -> Store:
    """Подписка «a» с сервером s1, ручной сервер m1, группа на оба и правило на неё."""
    store = Store(tmp_path / name)
    sub = Subscription("A", "https://a.example/sub", id="a1")
    store.catalog.subscriptions.append(sub)
    store.catalog.set_servers("a1", [_server("s1", "a1")])
    store.catalog.set_servers(MANUAL, [_server("m1", MANUAL)])
    s1, m1 = store.catalog.servers_in("a1")[0], store.catalog.servers_in(MANUAL)[0]
    store.groups.append(Group("G", pinned=[store.catalog.ref(s1)], free=store.catalog.ref(m1), working=s1.id,
                              port=10808, enabled=True, id="g1"))
    store.rules.append(Rule("app", ["app.exe"], action=GROUP, group_id="g1"))
    store.selected = "g1"
    store.settings.routing_enabled = True
    store.settings.first_port = 20000
    return store


def _no_port() -> int:
    raise AssertionError("порт не нужен")


def _roundtrip(store: Store, tmp_path, parts=set(archive.PARTS), servers=True) -> archive.Archive:
    path = tmp_path / "backup.zip"
    archive.write(path, archive.dump(store, parts, servers))
    return archive.read(path)


def test_roundtrip_parts_and_local_settings(tmp_path):
    found = _roundtrip(_store(tmp_path), tmp_path)
    assert found.parts == set(archive.PARTS) and found.has_servers and not found.skipped
    assert found.settings.first_port == 20000 and found.settings.routing_enabled is False  # не уходит в архив
    assert found.sources == {"a1": "https://a.example/sub"}
    local = Store(tmp_path / "b")
    local.settings.routing_enabled = True
    assert archive.settings(local, found).routing_enabled is True


def test_without_servers_only_manual(tmp_path):
    found = _roundtrip(_store(tmp_path), tmp_path, {archive.SUBS}, servers=False)
    assert found.parts == {archive.SUBS} and not found.has_servers and list(found.servers) == [MANUAL]


def test_add_subscriptions_keeps_current(tmp_path):
    """Без замены: подписка с тем же URL не меняется, новые добавляются, текущие остаются; занятый id — новый."""
    found = _roundtrip(_store(tmp_path), tmp_path)
    local = Store(tmp_path / "b")
    local.catalog.subscriptions += [Subscription("Mine", "https://a.example/sub", id="x1"),
                                    Subscription("Other", "https://o.example", id="a1")]
    local.catalog.set_servers("x1", [])
    local.catalog.set_servers("a1", [_server("o1", "a1")])
    found.subs.append(Subscription("New", "https://n.example", id="x1"))
    load = archive.put_subscriptions(local, found, servers=True, replace_all=False)
    subs = local.catalog.subscriptions
    assert [s.name for s in subs] == ["Mine", "Other", "New"] and subs[0].id == "x1"
    assert subs[2].id not in ("x1", "a1") and load == [subs[2].id]
    assert [s.name for s in local.catalog.servers_in(MANUAL)] == ["m1"]


def test_replace_subscriptions(tmp_path):
    """С заменой: совпавшая по URL — поля из архива под своим id, отсутствующая в архиве удаляется."""
    found = _roundtrip(_store(tmp_path), tmp_path)
    local = Store(tmp_path / "b")
    local.catalog.subscriptions += [Subscription("Mine", "https://a.example/sub", id="x1"),
                                    Subscription("Gone", "https://g.example", id="z1")]
    local.catalog.set_servers("x1", [])
    local.catalog.set_servers("z1", [])
    load = archive.put_subscriptions(local, found, servers=True, replace_all=True)
    assert [(s.id, s.name) for s in local.catalog.subscriptions] == [("x1", "A")] and not load
    assert [s.source for s in local.catalog.servers_in("x1")] == ["x1"] and "z1" not in local.catalog.server_lists()


def test_groups_follow_subscription_url(tmp_path):
    """Ссылки групп переходят на подписку с тем же URL; рабочий сервер и правило — как в архиве."""
    found = _roundtrip(_store(tmp_path), tmp_path)
    local = Store(tmp_path / "b")
    local.catalog.subscriptions.append(Subscription("Mine", "https://a.example/sub", id="x1"))
    local.catalog.set_servers("x1", [_server("s1", "x1")])
    local.catalog.set_servers(MANUAL, [_server("m1", MANUAL)])
    assert archive.put_groups(local, found, True, _no_port) == 0
    g = local.groups.get("g1")
    assert [r.sub_id for r in g.refs] == ["x1", MANUAL] and local.catalog.resolve(g).name == "s1"
    assert local.rules[0].group_id == "g1" and local.selected == "g1"


def test_relink_moves_working(tmp_path):
    """Ссылка без сервера с её id находит его по ключу; рабочий переходит вместе с ней."""
    store = _store(tmp_path)
    s1 = store.catalog.servers_in("a1")[0]
    g = Group("s1", [Ref("a1", "old", s1.key, "")], working="old", kind=AUTO_GROUP)
    store.catalog.relink(g)
    assert (g.pinned[0].server_id, g.pinned[0].name, g.working) == (s1.id, "s1", s1.id)


def test_groups_with_missing_servers(tmp_path):
    """Группа загружается и без своих подписок и серверов — они считаются; ещё не загруженные — нет."""
    found = _roundtrip(_store(tmp_path), tmp_path)
    local = Store(tmp_path / "b")
    assert archive.put_groups(local, found, True, _no_port) == 2  # нет подписки, нет ручного сервера
    assert [r.name for r in local.groups.get("g1").refs] == ["s1", "m1"]
    local = Store(tmp_path / "c")
    local.catalog.subscriptions.append(Subscription("Mine", "https://a.example/sub", id="x1"))
    local.catalog.set_servers("x1", [])  # загружается
    assert archive.put_groups(local, found, True, _no_port) == 1
    local.set_servers("x1", [_server("s1", "x1")])  # загрузилась: ссылка находит сервер
    assert local.catalog.resolve(local.groups.get("g1")).name == "s1"


def test_add_groups_to_current(tmp_path):
    """Без замены: занятые id, имя и порт — новые, правила — после текущих, выбранная и «Все остальные» — свои;
    автогруппа сервера, у которого она уже есть, не добавляется — правила переходят в существующую."""
    found = _roundtrip(_store(tmp_path), tmp_path)
    found.groups.append(Group("s1", pinned=[replace(found.groups[0].pinned[0])], port=10808,
                              kind="auto", id="t1"))
    found.rules.append(Rule("auto", ["b.exe"], action=GROUP, group_id="t1"))
    local = _store(tmp_path, "b")
    local.groups.append(Group("auto", pinned=[local.groups[0].pinned[0]], port=10809, kind="auto", id="t0"))
    local.rules.others.action, others = GROUP, local.rules.others
    local.selected = "g1"
    assert archive.put_groups(local, found, False, lambda: 30000) == 0
    added = local.groups[2]
    assert [g.id for g in local.groups] == ["g1", "t0", added.id] and added.id != "g1"
    assert (added.name, added.port) == ("G (2)", 30000)
    assert [(r.name, r.group_id) for r in local.rules] == [("app", "g1"), ("app", added.id), ("auto", "t0")]
    assert len({r.id for r in local.rules}) == 3 and local.rules.others is others and local.selected == "g1"


def test_old_archive_tolerated(tmp_path):
    """Незнакомые поля отбрасываются, записи без обязательных полей пропускаются, частей может не быть."""
    path = tmp_path / "old.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("groups.json", json.dumps({
            "groups": [{"name": "G", "pinned": [{"sub_id": "a1", "server_id": "s", "extra": 1}], "color": "red"},
                       {"port": 1}],
            "rules": [{"name": "r", "processes": ["a.exe"]}, "bad"]}))
    found = archive.read(path)
    assert found.parts == {archive.GROUPS} and found.skipped == 2
    assert [g.name for g in found.groups] == ["G"] and found.groups[0].pinned[0].key == ""
    assert [r.name for r in found.rules] == ["r"] and found.others is None


@pytest.mark.parametrize("content", [None, b"not a zip"])
def test_not_an_archive(tmp_path, content):
    path = tmp_path / "x.zip"
    if content is None:
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("readme.txt", "x")
    else:
        path.write_bytes(content)
    with pytest.raises(ValueError):
        archive.read(path)


def test_restore_chosen_parts(tmp_path):
    """Только отмеченные и имеющиеся части; подписки без серверов загружаются, изменения — через Changes."""
    found = _roundtrip(_store(tmp_path), tmp_path, {archive.SUBS, archive.GROUPS}, servers=False)
    local = Store(tmp_path / "b")
    calls = []
    changes = SimpleNamespace(post_event=lambda *a: calls.append(a), rules=lambda: calls.append(("rules",)))
    subs = SimpleNamespace(refresh=lambda sid: calls.append(("refresh", sid)))
    backup = Backup(local, changes, subs, lambda s: calls.append(("settings",)))
    done = backup.restore(found, set(archive.PARTS), servers=True, replace_subs=False, replace_groups=True)
    assert done.parts == [archive.SUBS, archive.GROUPS] and done.missing == 0  # a1 ещё загружается
    assert calls == [("subs",), ("rules",), ("refresh", "a1")]
    assert [r.sub_id for r in local.groups.get("g1").refs] == ["a1", MANUAL]
    assert isinstance(local.groups.get("g1").pinned[0], Ref)


def test_write_lzma(tmp_path):
    path = tmp_path / "backup.zip"
    archive.write(path, archive.dump(_store(tmp_path), set(archive.PARTS), True))
    with zipfile.ZipFile(path) as z:
        assert {i.compress_type for i in z.infolist()} == {zipfile.ZIP_LZMA}
