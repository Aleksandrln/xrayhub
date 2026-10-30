"""Сборка конфигов xray.

Схема тегов (один процесс xray, у каждого локального порта свой набор объектов):
  in-{port}                        — локальный inbound (mixed: SOCKS5 + HTTP), не меняется при смене сервера
  px-{port}-{gen}[-{orig}]         — outbound сервера
  obs-{port}-{gen}-{orig}          — outbound JSON-конфига с балансировщиком (попадает под burstObservatory)
  bl-{port}-{gen}-{orig}           — балансировщик
  r-{port}-{gen}-{i}               — правило маршрутизации (ruleTag)
  hub, hub-r-{port}-{gen}-{i}      — хаб маршрутизации по приложениям (hub_fragment): inbound и копии правил порта
                                     для его пользователей хаба
gen растёт при каждой смене сервера на порту: старые и новые outbounds порта какое-то время живут
в процессе одновременно, и одинаковый тег дал бы «existing tag found».

Статические части (базовый конфиг, inbound порта) — шаблоны в assets/xray.toml.
"""
from __future__ import annotations

import copy
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from common import loopback
from common.parser.models import Server

_OBS_PREFIX = "obs-"
_HUB_TAG = "hub"
_LOCAL_PROTOCOLS = ("socks", "http", "mixed")
DEFAULT_PROBE_URL = "http://www.gstatic.com/generate_204"
_TEMPLATE_PATH = Path(__file__).parents[2] / "assets" / "xray.toml"

_VAR = re.compile(r"\$\{(\w+)\}")


def _load_templates(path: Path = _TEMPLATE_PATH) -> dict:
    t = tomllib.loads(path.read_text("utf-8"))
    obs = t["base"]["outbounds"]
    if not obs or obs[0].get("protocol") != "blackhole":
        raise ValueError(f"{path}: первый outbound base должен быть blackhole")
    if t["base"]["routing"].get("rules") or t["base"]["routing"].get("balancers"):
        raise ValueError(f"{path}: rules и balancers в base.routing должны быть пустыми — "
                         "горячая перенастройка заменяет их целиком")
    return t


_TEMPLATES = _load_templates()


def _render(node: Any, **env: Any) -> Any:
    """Копия шаблона с подставленными ${имя}. Неизвестная переменная — KeyError."""
    if isinstance(node, dict):
        return {k: _render(v, **env) for k, v in node.items()}
    if isinstance(node, list):
        return [_render(v, **env) for v in node]
    if isinstance(node, str):
        if m := _VAR.fullmatch(node):
            return env[m[1]]
        return _VAR.sub(lambda m: str(env[m[1]]), node)
    return node


def inbound_tag(port: int) -> str:
    return f"in-{port}"


def _inbound(port: int, listen: str, tag: str | None = None, auth: tuple[str, str] | None = None,
             sniffing: dict | None = None) -> dict:
    ib = _render(_TEMPLATES["inbound"], tag=tag or inbound_tag(port), listen=listen, port=port)
    if auth:
        ib["settings"].update(auth="password", accounts=[{"user": auth[0], "pass": auth[1]}])
    if sniffing:
        ib["sniffing"] = sniffing
    return ib


@dataclass
class Fragment:
    """Всё, что xray нужно для одного локального порта."""
    port: int
    inbound: dict
    outbounds: list[dict] = field(default_factory=list)
    rules: list[dict] = field(default_factory=list)
    balancers: list[dict] = field(default_factory=list)
    users: dict[str, int] = field(default_factory=dict)  # пользователь хаба → порт: его правила и статистика

    @property
    def outbound_tags(self) -> list[str]:
        return [o["tag"] for o in self.outbounds]

    @property
    def hub(self) -> bool:
        """Хаб маршрутизации по приложениям (hub_fragment)."""
        return self.inbound["tag"] == _HUB_TAG


def fragment(server: Server, port: int, gen: int, listen: str = loopback.HOST,
             auth: tuple[str, str] | None = None) -> Fragment:
    if server.is_json:
        return _json_fragment(server.config, port, gen, listen, auth)
    ob = copy.deepcopy(server.outbound)
    ob["tag"] = f"px-{port}-{gen}"
    rule = {"ruleTag": f"r-{port}-{gen}-0", "inboundTag": [inbound_tag(port)], "outboundTag": ob["tag"]}
    return Fragment(port, _inbound(port, listen, auth=auth), [ob], [rule])


def hub_fragment(port: int, secret: str, users: list[str], routes: dict[str, int]) -> Fragment:
    """Хаб маршрутизации по приложениям: sing-box шлёт трафик правила с пользователем socks его слота, routes —
    пользователь → порт группы. Правила хаба — копии правил порта (routing), трафик идёт в outbounds
    и балансировщики порта: действуют правила порта (JSON-конфиги). Пользователь без порта уходит в block
    (первый outbound — маршрут по умолчанию). Слушает только 127.0.0.1."""
    ib = _inbound(port, loopback.HOST, tag=_HUB_TAG)
    ib["settings"].update(auth="password", accounts=[{"user": u, "pass": secret} for u in users])
    return Fragment(port, ib, users=dict(routes))


def _hub_rules(hub: Fragment, ports: dict[int, Fragment]) -> list[dict]:
    """Правила поднятых портов для их пользователей хаба: зависят от фрагментов портов, поэтому собираются вместе
    со всеми правилами процесса. Условия правил порта сохраняются, вход — hub с пользователями этого порта."""
    users: dict[int, list[str]] = {}
    for u, p in hub.users.items():
        users.setdefault(p, []).append(u)
    return [r | {"ruleTag": f"hub-{r['ruleTag']}", "inboundTag": [_HUB_TAG], "user": us}
            for p, us in sorted(users.items()) if p in ports for r in ports[p].rules]


def _json_fragment(cfg: dict, port: int, gen: int, listen: str, auth) -> Fragment:
    """Полный xray-JSON из подписки → фрагмент. Сохраняются outbounds, правила и балансировщики;
    правила привязываются к нашему inbound. dns/observatory конфига не переносятся (они глобальные)."""
    c = copy.deepcopy(cfg)
    routing = c.get("routing") or {}
    has_balancers = bool(routing.get("balancers"))
    prefix = f"{_OBS_PREFIX if has_balancers else 'px-'}{port}-{gen}-"
    in_tag = inbound_tag(port)

    local_tags = {i.get("tag") for i in c.get("inbounds", []) if i.get("protocol") in _LOCAL_PROTOCOLS}
    local = [i for i in c.get("inbounds", []) if i.get("protocol") in _LOCAL_PROTOCOLS]
    sniff = local[0].get("sniffing") if local else None

    outbounds, tag_map = [], {}
    for i, ob in enumerate(c.get("outbounds", [])):
        orig = ob.get("tag") or f"ob{i}"
        ob["tag"] = tag_map[orig] = prefix + orig
        outbounds.append(ob)
    if not outbounds:
        raise ValueError("в конфиге нет outbounds")

    def remap(tag):
        return tag_map.get(tag)

    for ob in outbounds:
        if (ps := ob.get("proxySettings")) and ps.get("tag"):
            ps["tag"] = remap(ps["tag"]) or ps["tag"]
        sock = (ob.get("streamSettings") or {}).get("sockopt") or {}
        if sock.get("dialerProxy"):
            sock["dialerProxy"] = remap(sock["dialerProxy"]) or sock["dialerProxy"]

    bal_map = {}
    balancers = []
    for b in routing.get("balancers", []):
        b = copy.deepcopy(b)
        bal_map[b["tag"]] = b["tag"] = f"bl-{port}-{gen}-{b['tag']}"
        b["selector"] = [prefix + s for s in b.get("selector", [])]
        if b.get("fallbackTag"):
            b["fallbackTag"] = remap(b["fallbackTag"]) or b["fallbackTag"]
        elif b["selector"]:
            first = next((o["tag"] for o in outbounds if o["tag"].startswith(b["selector"][0])), None)
            if first:
                b["fallbackTag"] = first
        balancers.append(b)

    rules = []
    for r in routing.get("rules", []):
        if r.get("type", "field") != "field":
            continue
        tags = r.get("inboundTag")
        if tags and not (set(tags) & local_tags):
            continue  # правило для чужих inbound (api, dns-in, tun)
        r = copy.deepcopy(r)
        r.pop("type", None)
        r["inboundTag"] = [in_tag]
        if "outboundTag" in r:
            if not (t := remap(r["outboundTag"])):
                continue
            r["outboundTag"] = t
        if "balancerTag" in r:
            if not (t := bal_map.get(r["balancerTag"])):
                continue
            r["balancerTag"] = t
        r["ruleTag"] = f"r-{port}-{gen}-{len(rules)}"
        rules.append(r)

    # Остальной трафик порта — в первый outbound конфига (в xray он маршрут по умолчанию).
    rules.append({"ruleTag": f"r-{port}-{gen}-{len(rules)}", "inboundTag": [in_tag],
                  "outboundTag": outbounds[0]["tag"]})
    return Fragment(port, _inbound(port, listen, auth=auth, sniffing=sniff), outbounds, rules, balancers)


def base_config(api_port: int, loglevel: str = "warning", probe_url: str = DEFAULT_PROBE_URL) -> dict:
    return _render(_TEMPLATES["base"], api_port=api_port, loglevel=loglevel, probe_url=probe_url,
                   obs_prefix=_OBS_PREFIX)


def routing(fragments: list[Fragment]) -> dict:
    """Все правила и балансировщики портов и хаба: горячая перенастройка заменяет ими routing процесса целиком."""
    ports = {f.port: f for f in fragments if not f.hub}
    return {"rules": [r for f in fragments for r in (f.rules if f.port in ports else _hub_rules(f, ports))],
            "balancers": [b for f in fragments for b in f.balancers]}


def _full_config(base: dict, fragments: list[Fragment]) -> dict:
    c = copy.deepcopy(base)
    for f in fragments:
        c["inbounds"].append(f.inbound)
        c["outbounds"].extend(f.outbounds)
    c["routing"].update(routing(fragments))
    return c


def batch_config(fragments: list[Fragment], probe_url: str = DEFAULT_PROBE_URL) -> dict:
    """Отдельный временный процесс для пинга: у каждого сервера свой порт."""
    c = base_config(api_port=0, probe_url=probe_url)
    c.pop("api")
    c.pop("stats")
    c.pop("policy")
    c["log"] = {"loglevel": "error", "access": "none"}
    return _full_config(c, fragments)
