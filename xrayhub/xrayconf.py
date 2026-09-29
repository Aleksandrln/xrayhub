"""Сборка конфигов xray.

Схема тегов (один процесс xray, у каждого локального порта свой набор объектов):
  in-{port}                        — локальный inbound (mixed: SOCKS5 + HTTP), не меняется при смене сервера
  px-{port}-{gen}[-{orig}]         — outbound сервера
  obs-{port}-{gen}-{orig}          — outbound JSON-конфига с балансировщиком (попадает под burstObservatory)
  bl-{port}-{gen}-{orig}           — балансировщик
  r-{port}-{gen}-{i}               — правило маршрутизации (ruleTag)
gen растёт при каждой смене сервера на порту: теги старого и нового набора не пересекаются,
поэтому горячая замена не упирается в «tag already exists».

Статические части (базовый конфиг, inbound порта) — шаблоны в assets/xray.toml.
"""
from __future__ import annotations

import copy
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .links import PROXY_PROTOCOLS, Server

OBS_PREFIX = "obs-"
LOCAL_PROTOCOLS = ("socks", "http", "mixed")
DEFAULT_PROBE_URL = "https://www.gstatic.com/generate_204"
TEMPLATE_PATH = Path(__file__).parent / "assets" / "xray.toml"

_VAR = re.compile(r"\$\{(\w+)\}")


def load_templates(path: Path = TEMPLATE_PATH) -> dict:
    t = tomllib.loads(path.read_text("utf-8"))
    obs = t["base"]["outbounds"]
    if not obs or obs[0].get("protocol") != "blackhole":
        raise ValueError(f"{path}: первый outbound base должен быть blackhole")
    return t


TEMPLATES = load_templates()


def render(node, **env):
    """Копия шаблона с подставленными ${имя}. Неизвестная переменная — KeyError."""
    if isinstance(node, dict):
        return {k: render(v, **env) for k, v in node.items()}
    if isinstance(node, list):
        return [render(v, **env) for v in node]
    if isinstance(node, str):
        if m := _VAR.fullmatch(node):
            return env[m[1]]
        return _VAR.sub(lambda m: str(env[m[1]]), node)
    return node


def inbound_tag(port: int) -> str:
    return f"in-{port}"


def inbound(port: int, listen: str, tag: str | None = None, auth: tuple[str, str] | None = None,
            sniffing: dict | None = None) -> dict:
    ib = render(TEMPLATES["inbound"], tag=tag or inbound_tag(port), listen=listen, port=port)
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

    @property
    def outbound_tags(self) -> list[str]:
        return [o["tag"] for o in self.outbounds]

    @property
    def rule_tags(self) -> list[str]:
        return [r["ruleTag"] for r in self.rules]

    def routing(self) -> dict:
        r: dict = {"rules": self.rules}
        if self.balancers:
            r["balancers"] = self.balancers
        return {"routing": r}


def fragment(server: Server, port: int, gen: int, listen: str = "127.0.0.1",
             auth: tuple[str, str] | None = None) -> Fragment:
    if server.is_json:
        return _json_fragment(server.config, port, gen, listen, auth)
    ob = copy.deepcopy(server.outbound)
    ob["tag"] = f"px-{port}-{gen}"
    rule = {"ruleTag": f"r-{port}-{gen}-0", "inboundTag": [inbound_tag(port)], "outboundTag": ob["tag"]}
    return Fragment(port, inbound(port, listen, auth=auth), [ob], [rule])


def _json_fragment(cfg: dict, port: int, gen: int, listen: str, auth) -> Fragment:
    """Полный xray-JSON из подписки → фрагмент. Сохраняются outbounds, правила и балансировщики;
    правила привязываются к нашему inbound. dns/observatory конфига не переносятся (они глобальные)."""
    c = copy.deepcopy(cfg)
    routing = c.get("routing") or {}
    has_balancers = bool(routing.get("balancers"))
    prefix = f"{OBS_PREFIX if has_balancers else 'px-'}{port}-{gen}-"
    in_tag = inbound_tag(port)

    local_tags = {i.get("tag") for i in c.get("inbounds", []) if i.get("protocol") in LOCAL_PROTOCOLS}
    local = [i for i in c.get("inbounds", []) if i.get("protocol") in LOCAL_PROTOCOLS]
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
    return Fragment(port, inbound(port, listen, auth=auth, sniffing=sniff), outbounds, rules, balancers)


def base_config(api_port: int, loglevel: str = "warning", probe_url: str = DEFAULT_PROBE_URL) -> dict:
    return render(TEMPLATES["base"], api_port=api_port, loglevel=loglevel, probe_url=probe_url,
                  obs_prefix=OBS_PREFIX)


def full_config(base: dict, fragments: list[Fragment]) -> dict:
    c = copy.deepcopy(base)
    for f in fragments:
        c["inbounds"].append(f.inbound)
        c["outbounds"].extend(f.outbounds)
        c["routing"]["rules"].extend(f.rules)
        c["routing"]["balancers"].extend(f.balancers)
    return c


def batch_config(pairs: list[tuple[Server, int]]) -> dict:
    """Отдельный временный процесс для пинга: у каждого сервера свой порт."""
    c = base_config(api_port=0)
    c.pop("api")
    c.pop("stats")
    c.pop("policy")
    c["log"] = {"loglevel": "error", "access": "none"}
    return full_config(c, [fragment(s, p, 0) for s, p in pairs])


def is_proxy_outbound(ob: dict) -> bool:
    return ob.get("protocol") in PROXY_PROTOCOLS
