"""gui/pages/connections.py: правило для папки программы."""
from types import SimpleNamespace

from app.state.models import Rule
from app.state.store import Store
from gui.pages import connections


def test_folder_of_program():
    assert [connections._folder(p) for p in ("D:\\Games\\x.exe", "D:\\x.exe", "/opt/app/x", "x.exe", "")] == [
        "D:\\Games\\", "D:\\", "/opt/app/", "", ""]


def test_folder_rule(tmp_path):
    """«Правило для папки…»: новое правило с папкой, действие не выбрано; папка уже в правиле — открывается оно."""
    store, opened = Store(tmp_path), []
    dialogs = SimpleNamespace(rule=lambda on_save, rule, new: opened.append((rule, new)))
    page = SimpleNamespace(ctrl=SimpleNamespace(store=store), _win=SimpleNamespace(dialogs=dialogs),
                           _on_rule_saved=None)
    connections.ConnectionsPage._on_folder_rule(page, "D:\\Games\\")
    (draft, new), = opened
    assert (draft.processes, draft.action, new) == (["D:\\Games\\"], "", True)
    mine = Rule(processes=["x.exe", "d:\\games\\"])
    store.rules.append(mine)
    connections.ConnectionsPage._on_folder_rule(page, "D:\\Games\\")
    assert opened[-1] == (mine, False)
