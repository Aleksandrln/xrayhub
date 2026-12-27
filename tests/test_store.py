"""app/state/store.py и models.py: каталоги, запись из нескольких потоков, файлы прежнего формата."""
import threading

import pytest

from app.state.models import Group, Subscription, View
from app.state.store import Store
from fakes import loaded
from helpers import run_threads


def test_store_save_concurrent(tmp_path):
    """Загрузки подписок сохраняют store из нескольких потоков, GUI — из своего."""
    s = Store(tmp_path)
    s.catalog.subscriptions = [Subscription(f"s{i}", f"https://a.example.ru/{i}") for i in range(200)]
    errors = []

    def work():
        try:
            for i in range(30):
                s.catalog.set_servers(f"x{threading.get_ident()}-{i}", [])
                s.collapsed.add(f"{threading.get_ident()}-{i}")
                s.save()
        except Exception as e:  # noqa: BLE001 — ошибка потока проверяется ниже
            errors.append(e)
    run_threads(*[work] * 6)
    assert not errors
    assert len(loaded(tmp_path).catalog.subscriptions) == 200


def test_store_creates_state_dir(tmp_path):
    """Каталог состояния есть сразу: applog открывает в нём лог до первого сохранения."""
    s = Store(tmp_path / "a" / "b")
    assert s.log.parent.is_dir() and s.log.parent == s.path.parent


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_store_home(tmp_path, monkeypatch, platform):
    """Каталог программы: Windows — у exe, рядом с xray_config и log; иначе — сам каталог состояния."""
    monkeypatch.setattr("sys.platform", platform)
    root = tmp_path / "xray_config"
    s = Store(root)
    assert (s.home, s.log.parent) == ((tmp_path, tmp_path / "log") if platform == "win32" else (root, root))


def test_view_grouping_fallback():
    """Группировки серверов «group» больше нет: из старого state.json — по подписке."""
    assert View.from_dict({"grouping": "group"}).grouping == "sub"
    assert View.from_dict({"grouping": "country"}).grouping == "country"


def test_group_refs_malformed():
    """pinned не списком и free не словарём (state.json другого формата) — пустые, загрузка не падает."""
    ref = {"sub_id": "s", "server_id": "x"}
    g = Group.from_dict({"name": "g", "pinned": [ref], "free": [ref | {"server_id": "y"}]})
    assert [r.server_id for r in g.pinned] == ["x"] and g.free is None
    assert Group.from_dict({"name": "g", "pinned": None, "free": None}).refs == []
    assert g.ref("x") is g.pinned[0] and g.ref("y") is None
