"""gui/pages/servers.py: порядок и разделы списка серверов."""
from types import SimpleNamespace

from gui.pages import servers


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
