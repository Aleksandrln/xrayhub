"""Правила XrayHub → состояние роутера и правила портов групп в xray."""
from engine.routing import plan as routing
from engine.routing.plan import BLOCK, DIRECT, HubGroup, Route


def test_router_state():
    """Формат команды apply (docs/router.md): программы — отдельно от адресов и сетей, диапазоны портов — через «:»."""
    routes = [Route("s", BLOCK, domains=[" a.com", ".b.com"], ip_cidr=["10.0.0.0/8"], ports=[443, "8000-9000", ":1024"]),
              Route("a", "g1", ["a.exe", "C:\\B\\b.exe"], children=True, override=True),
              Route("b", DIRECT, ["c.exe"], override=True)]
    state = routing.router_state(routes, "g1", {"g1": HubGroup("uuid", 7, "ssh")}, 20001, ["xray.exe"])
    assert state == {
        "hub_port": 20001, "groups": {"g1": {"name": "ssh", "user": "uuid", "rev": 7}}, "protect": ["xray.exe"],
        "others": {"action": "group", "group": "g1"},
        "rules": [{"id": "s", "action": "block", "domains": ["a.com", ".b.com"], "cidrs": ["10.0.0.0/8"],
                   "ports": ["443", "8000:9000", ":1024"]},
                  {"id": "a", "action": "group", "group": "g1", "apps": ["a.exe", "C:\\B\\b.exe"], "children": True,
                   "override": True},
                  {"id": "b", "action": "direct", "apps": ["c.exe"], "children": False, "override": False}]}


def test_port_rule():
    """Правило для портов в xray: только без приложений и с условием; суффиксы и диапазоны — как в роутере."""
    assert routing.port_rule(Route("", DIRECT, ["a.exe"], domains=["x.com"])) is None
    assert routing.port_rule(Route("", DIRECT)) is None
    pr = routing.port_rule(Route("", "g1", domains=["Example.com", ".sub.org"], ip_cidr=["1.2.3.4"],
                                 ports=[443, "8000-9000", ":1024", "60000:"]))
    assert pr.target == "g1" and pr.match == {
        "domain": ["domain:example.com", "regexp:\\.sub\\.org$"], "ip": ["1.2.3.4"],
        "port": "443,8000-9000,1-1024,60000-65535"}
