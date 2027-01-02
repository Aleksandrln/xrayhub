"""Сборка конфигов xray.

Основной процесс — серверы всех групп и вход hub (VLESS): в него приходят передние процессы портов групп
(front_config, пользователь port_user) и роутер sing-box (правила приложений, пользователь app_user). Правило
выбирается по пользователю. Схема тегов основного процесса (у каждой группы свой набор объектов, group — её id):
  hub                              — вход хаба
  px-{group}-{gen}[-{orig}]        — outbound сервера
  obs-{group}-{gen}-{orig}         — outbound JSON-конфига с балансировщиком (попадает под burstObservatory)
  bl-{group}-{gen}-{orig}          — балансировщик
  r-{group}-{gen}-{i}              — правило маршрутизации (ruleTag)
  h-{i}[-{j}]                      — правило XrayHub без приложений для портов групп (PortRule)
gen растёт при каждой смене сервера группы: старые и новые outbounds группы какое-то время живут
в процессе одновременно, и одинаковый тег дал бы «existing tag found».

Статические части (базовый конфиг, вход хаба, передний процесс, inbound пинга) — шаблоны в assets/xray.toml.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from common import loopback, paths
from common.parser.models import Server, ob_tls
from common.texts import T

_OBS_PREFIX = "obs-"
HUB_TAG = "hub"
_OWN_OUTBOUNDS = ("direct", "block")  # цели PortRule, кроме групп
_LOCAL_PROTOCOLS = ("socks", "http", "mixed")
DEFAULT_PROBE_URL = "http://www.gstatic.com/generate_204"
_TEMPLATE_PATH = paths.ASSETS / "xray.toml"

_VAR = re.compile(r"\$\{(\w+)\}")


def _load_templates(path: Path = _TEMPLATE_PATH) -> dict:
    t = tomllib.loads(path.read_text("utf-8"))
    obs = t["base"]["outbounds"]
    if not obs or obs[0].get("protocol") != "blackhole":
        raise ValueError(T.xray.base_blackhole.format(path=path))
    if t["base"]["routing"].get("rules") or t["base"]["routing"].get("balancers"):
        raise ValueError(T.xray.base_routing.format(path=path))
    return t


_TEMPLATES = _load_templates()


def min_version() -> str:
    """Самый старый xray, который запускается с шаблоном."""
    return _TEMPLATES["base"]["version"]["min"]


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


def port_user(group: str) -> str:
    """Пользователь хаба передних процессов группы: порта и временного (Fronts.temporary)."""
    return f"port-{group}"


def app_user(group: str) -> str:
    """Пользователь хаба роутера sing-box: трафик правил приложений в группу."""
    return f"app-{group}"


@dataclass
class Fragment:
    """Сервер группы (group — её id) в основном процессе, gen — в тегах: у каждого сервера свой. Правила — без входа
    и пользователя: их задаёт сборка (routing — вход hub и пользователи группы, batch_config — свой inbound)."""
    group: str
    outbounds: list[dict] = field(default_factory=list)
    routing_rules: list[dict] = field(default_factory=list)
    balancers: list[dict] = field(default_factory=list)
    gen: int = 0


@dataclass
class PortRule:
    """Правило XrayHub без приложений для трафика портов групп (пользователи port_user): условия xray (domain, ip,
    port) и цель — id группы, "direct" или "block"."""
    match: dict
    target: str


def _front_rules(rules: list[PortRule], fragments: list[Fragment], users: list[str]) -> list[dict]:
    """Правила для пользователей users, до правил групп. Цель — группа: её правила с условиями PortRule (AND); правило
    группы с тем же полем пропускается — пересечение двух списков xray не выразит. Группы-цели нет в ядре — правила
    нет."""
    frags = {f.group: f for f in fragments}
    out = []
    for i, pr in enumerate(rules if users else ()):
        base = pr.match | {"inboundTag": [HUB_TAG], "user": users}
        if pr.target in _OWN_OUTBOUNDS:
            out.append(base | {"ruleTag": f"h-{i}", "outboundTag": pr.target})
        elif f := frags.get(pr.target):
            out += [r | base | {"ruleTag": f"h-{i}-{j}"} for j, r in enumerate(f.routing_rules)
                    if not r.keys() & pr.match.keys()]
    return out


def _balancers(items: list[dict], group: str, gen: int, prefix: str, tags: dict[str, str]) -> dict[str, dict]:
    """Балансировщики xray-JSON: прежний тег → балансировщик с новыми тегами. tags — новые теги outbounds. Без
    fallbackTag — первый outbound первого селектора."""
    out = {}
    for b in items:
        orig = b["tag"]
        b["tag"] = f"bl-{group}-{gen}-{orig}"
        b["selector"] = [prefix + s for s in b.get("selector", [])]
        if fallback := b.get("fallbackTag"):
            b["fallbackTag"] = tags.get(fallback, fallback)
        elif b["selector"] and (first := next((t for t in tags.values() if t.startswith(b["selector"][0])), None)):
            b["fallbackTag"] = first
        out[orig] = b
    return out


def _own_rules(items: list[dict], local: set[str], tags: dict[str, str], balancers: dict[str, dict]) -> list[dict]:
    """Правила xray-JSON для входов local (и без входа) с новыми тегами; правило, цели которого нет, пропускается."""
    out = []
    for r in items:
        inbounds = r.get("inboundTag")
        if r.get("type", "field") != "field" or inbounds and not set(inbounds) & local:
            continue
        r = {k: v for k, v in r.items() if k not in ("type", "inboundTag", "user")}
        if "outboundTag" in r:
            if r["outboundTag"] not in tags:
                continue
            r["outboundTag"] = tags[r["outboundTag"]]
        if "balancerTag" in r:
            if r["balancerTag"] not in balancers:
                continue
            r["balancerTag"] = balancers[r["balancerTag"]]["tag"]
        out.append(r)
    return out


def _json_fragment(cfg: dict, group: str, gen: int) -> Fragment:
    """Полный xray-JSON из подписки → фрагмент. Сохраняются outbounds, правила и балансировщики; правила чужих
    inbound (api, dns, tun) отбрасываются. dns/observatory и sniffing локального inbound не переносятся: они общие
    для процесса или для входа хаба."""
    c = copy.deepcopy(cfg)
    routing = c.get("routing") or {}
    prefix = f"{_OBS_PREFIX if routing.get('balancers') else 'px-'}{group}-{gen}-"
    local = {i.get("tag") for i in c.get("inbounds", []) if i.get("protocol") in _LOCAL_PROTOCOLS}

    outbounds = c.get("outbounds", [])
    if not outbounds:
        raise ValueError(T.xray.no_outbounds)
    tags = {}  # прежний тег outbound → новый
    for i, ob in enumerate(outbounds):
        orig = ob.get("tag") or f"ob{i}"
        ob["tag"] = tags[orig] = prefix + orig
    for ob in outbounds:
        sockopt = (ob.get("streamSettings") or {}).get("sockopt") or {}
        for node, key in ((ob.get("proxySettings") or {}, "tag"), (sockopt, "dialerProxy")):
            if node.get(key):
                node[key] = tags.get(node[key], node[key])

    balancers = _balancers(routing.get("balancers", []), group, gen, prefix, tags)
    rules = _own_rules(routing.get("rules", []), local, tags, balancers)
    # Остальной трафик группы — в первый outbound конфига (в xray он маршрут по умолчанию).
    rules.append({"outboundTag": outbounds[0]["tag"]})
    return Fragment(group, outbounds, [r | {"ruleTag": f"r-{group}-{gen}-{i}"} for i, r in enumerate(rules)],
                    list(balancers.values()), gen)


def _drop_removed(outbounds: list[dict]) -> None:
    """allowInsecure удалён в xray 26: с ним outbound не загружается. Есть в xray-JSON подписок и в серверах,
    сохранённых прежними версиями."""
    for ob in outbounds:
        ob_tls(ob or {}).pop("allowInsecure", None)


def digest(server: Server) -> str:
    """Хеш того, что fragment берёт из сервера. Имени и описания в нём нет: переименование в подписке не должно
    переключать группу."""
    node = {k: server.config.get(k) for k in ("outbounds", "routing", "inbounds")} if server.is_json \
        else server.outbound
    return hashlib.sha256(json.dumps(node, sort_keys=True).encode()).hexdigest()


def fragment(server: Server, group: str, gen: int) -> Fragment:
    if server.is_json:
        f = _json_fragment(server.config, group, gen)
        _drop_removed(f.outbounds)
        return f
    ob = copy.deepcopy(server.outbound)
    _drop_removed([ob])
    ob["tag"] = f"px-{group}-{gen}"
    return Fragment(group, [ob], [{"ruleTag": f"r-{group}-{gen}-0", "outboundTag": ob["tag"]}], gen=gen)


def direct_fragment() -> Fragment:
    """Мимо серверов: outbound direct из [base] (batch_config)."""
    return Fragment("", [], [{"outboundTag": "direct"}])


def hub_inbound(port: int, users: list[str], secret: str) -> dict:
    """Вход хаба с учётными записями users (логины): UUID — loopback.user_id(secret, логин), email — логин."""
    ib = _render(_TEMPLATES["hub"], port=port)
    ib["settings"]["clients"] = [{"id": loopback.user_id(secret, u), "email": u} for u in users]
    return ib


def _base_config(api_port: int, loglevel: str = "warning", probe_url: str = DEFAULT_PROBE_URL) -> dict:
    return _render(_TEMPLATES["base"], api_port=api_port, loglevel=loglevel, probe_url=probe_url,
                   obs_prefix=_OBS_PREFIX)


def hub_config(api_port: int, hub_port: int, secret: str, loglevel: str = "warning",
               probe_url: str = DEFAULT_PROBE_URL) -> dict:
    """Основной процесс при запуске: вход хаба без пользователей."""
    c = _base_config(api_port, loglevel, probe_url)
    c["inbounds"].append(hub_inbound(hub_port, [], secret))
    return c


def routing(fragments: list[Fragment], users: dict[str, str], port_rules: list[PortRule] = ()) -> dict:
    """Правила и балансировщики основного процесса: горячая перенастройка заменяет ими routing целиком. users —
    пользователь хаба → id группы; правила группы — для входа hub и её пользователей, у группы без пользователей
    правил нет. port_rules — первыми, для передних процессов портов."""
    by_group: dict[str, list[str]] = {}
    fronts = []
    for u, g in sorted(users.items()):
        by_group.setdefault(g, []).append(u)
        if u == port_user(g):
            fronts.append(u)
    return {"rules": _front_rules(list(port_rules), fragments, fronts) +
                     [r | {"inboundTag": [HUB_TAG], "user": by_group[f.group]}
                      for f in fragments if f.group in by_group for r in f.routing_rules],
            "balancers": [b for f in fragments for b in f.balancers]}


@dataclass(frozen=True)
class _Transition:
    """Переход основного процесса от одних фрагментов и пользователей хаба к другим. Новые outbounds и пользователи
    добавляются до замены правил, старые удаляются после."""
    add_outbounds: list[dict]
    add_users: list[str]
    routing: dict | None   # новые правила и балансировщики; None — не изменились
    remove_users: list[str]
    remove_outbounds: list[str]


def transition(old: dict[str, Fragment], old_users: dict[str, str],
               new: dict[str, Fragment], new_users: dict[str, str],
               old_rules: list[PortRule] = (), new_rules: list[PortRule] = ()) -> _Transition:
    old_tags = {o["tag"] for f in old.values() for o in f.outbounds}
    new_tags = {o["tag"] for f in new.values() for o in f.outbounds}
    rules = routing(list(new.values()), new_users, new_rules)
    return _Transition([o for f in new.values() for o in f.outbounds if o["tag"] not in old_tags],
                       [u for u in new_users if u not in old_users],
                       None if rules == routing(list(old.values()), old_users, old_rules) else rules,
                       [u for u in old_users if u not in new_users],
                       sorted(old_tags - new_tags))


@dataclass(frozen=True)
class FrontSpec:
    """Что у переднего процесса порта группы может смениться; при той же спецификации он не перезапускается."""
    listen: str
    hub_port: int
    user_id: str
    auth: tuple[str, str] | None = None  # логин и пароль порта (SOCKS5 и HTTP); None — без пароля


def front_config(port: int, spec: FrontSpec, loglevel: str = "warning") -> dict:
    """Передний процесс порта группы: mixed на listen:port → VLESS в хаб с пользователем user_id."""
    c = _render(_TEMPLATES["front"], port=port, loglevel=loglevel, **vars(spec))
    if spec.auth:
        login, password = spec.auth
        c["inbounds"][0]["settings"] |= {"auth": "password", "accounts": [{"user": login, "pass": password}]}
    return c


def batch_config(fragments: dict[int, Fragment], probe_url: str = DEFAULT_PROBE_URL) -> dict:
    """Отдельный временный процесс для пинга: fragments — порт inbound на 127.0.0.1 → сервер."""
    c = _base_config(api_port=0, probe_url=probe_url)
    c.pop("api")
    c.pop("stats")
    c.pop("policy")
    c["log"] = {"loglevel": "error", "access": "none"}
    for port, f in fragments.items():
        tag = f"in-{port}"
        c["inbounds"].append(_render(_TEMPLATES["inbound"], tag=tag, port=port))
        c["outbounds"].extend(f.outbounds)
        c["routing"]["rules"].extend(r | {"inboundTag": [tag]} for r in f.routing_rules)
        c["routing"]["balancers"].extend(f.balancers)
    return c
