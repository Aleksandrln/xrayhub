"""Разбор share-ссылок (vless/vmess/trojan/ss/socks/http) и xray-JSON в Server."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
from dataclasses import asdict, dataclass
from urllib.parse import parse_qs, unquote, urlsplit

_PROXY_PROTOCOLS = {"vless", "vmess", "trojan", "shadowsocks", "socks", "http", "hysteria", "wireguard"}


class _LinkError(ValueError):
    pass


@dataclass
class Server:
    name: str
    protocol: str                 # протокол для отображения; "json" не используется — см. is_json
    address: str
    port: int
    raw: str                      # исходная ссылка или JSON-строка; по ней считается id
    outbound: dict | None = None  # для ссылок: готовый xray outbound
    config: dict | None = None    # для xray-JSON из подписки: полный конфиг
    source: str = "manual"        # id подписки или "manual"
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            self.id = hashlib.sha1(self.raw.encode()).hexdigest()[:12]

    @property
    def is_json(self) -> bool:
        return self.config is not None

    @property
    def label(self) -> str:
        """Строка вида 'VLESS / XHTTP / REALITY'."""
        ob = self.outbound or _main_outbound(self.config or {})
        parts = [self.protocol.upper()]
        if ob:
            ss = ob.get("streamSettings") or {}
            parts.append((ss.get("network") or "raw").upper())
            parts.append((ss.get("security") or "none").upper())
        if self.config and self.config.get("routing", {}).get("balancers"):
            parts.append("BALANCER")
        return " / ".join(parts)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Server":
        return cls(**d)


def _b64decode(s: str) -> bytes:
    s = "".join(s.split())
    s += "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s.replace("+", "-").replace("/", "_"))
    except (binascii.Error, ValueError) as e:
        raise _LinkError(f"невалидный base64: {e}") from e


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def _stream(q: dict, address: str) -> dict:
    net = (q.get("type") or "tcp").lower()
    if net in ("h2", "http"):
        net = "xhttp"
    sec = (q.get("security") or "none").lower()
    path, host = q.get("path"), q.get("host")
    ss: dict = {"network": net, "security": sec}

    if net == "ws":
        ss["wsSettings"] = _clean({"path": path or "/", "host": host})
    elif net == "httpupgrade":
        ss["httpupgradeSettings"] = _clean({"path": path or "/", "host": host})
    elif net == "xhttp":
        x = _clean({"path": path or "/", "host": host, "mode": q.get("mode")})
        if q.get("extra"):
            try:
                x["extra"] = json.loads(q["extra"])
            except json.JSONDecodeError as e:
                raise _LinkError(f"xhttp extra не JSON: {e}") from e
        ss["xhttpSettings"] = x
    elif net == "grpc":
        ss["grpcSettings"] = _clean({
            "serviceName": q.get("serviceName") or path,
            "authority": q.get("authority"),
            "multiMode": q.get("mode") == "multi" or None,
        })
    elif net in ("tcp", "raw") and q.get("headerType") == "http":
        ss["tcpSettings"] = {"header": {
            "type": "http",
            "request": _clean({"path": [path or "/"], "headers": {"Host": [host]} if host else None}),
        }}
    elif net == "kcp":
        ss["kcpSettings"] = _clean({"header": {"type": q.get("headerType") or "none"}, "seed": q.get("seed")})

    if sec == "tls":
        ss["tlsSettings"] = _clean({
            "serverName": q.get("sni") or host,
            "fingerprint": q.get("fp"),
            "alpn": [a for a in (q.get("alpn") or "").split(",") if a],
            "allowInsecure": q.get("allowInsecure") in ("1", "true") or None,
        })
    elif sec == "reality":
        if not q.get("pbk"):
            raise _LinkError("reality без pbk")
        ss["realitySettings"] = _clean({
            "serverName": q.get("sni"),
            "fingerprint": q.get("fp") or "chrome",
            "publicKey": q.get("pbk"),
            "shortId": q.get("sid"),
            "spiderX": q.get("spx"),
            "mldsa65Verify": q.get("pqv"),
        })
    return ss


def _query(url) -> dict:
    return {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}


def _hostport(url) -> tuple[str, int]:
    try:
        host, port = url.hostname, url.port
    except ValueError as e:
        raise _LinkError(f"порт: {e}") from e
    if not host or not port:
        raise _LinkError("нет адреса или порта")
    return host, port


def _name(fragment: str) -> str:
    """Имя из #fragment. Happ-формат «имя?serverDescription=<base64>» → «имя · описание»."""
    name, _, desc = unquote(fragment).partition("?serverDescription=")
    if desc:
        try:
            desc = _b64decode(desc).decode().strip()
        except (_LinkError, UnicodeDecodeError):
            desc = ""
    return f"{name} · {desc}" if desc else name


def _vless_trojan(link: str, proto: str) -> Server:
    u = urlsplit(link)
    host, port = _hostport(u)
    q = _query(u)
    secret = unquote(u.username or "")
    if not secret:
        raise _LinkError("нет uuid/пароля")
    if proto == "vless":
        settings = {"vnext": [{"address": host, "port": port, "users": [_clean({
            "id": secret, "encryption": q.get("encryption") or "none", "flow": q.get("flow"),
        })]}]}
    else:
        settings = {"servers": [{"address": host, "port": port, "password": secret}]}
        q.setdefault("security", "tls")
    ob = {"protocol": proto, "settings": settings, "streamSettings": _stream(q, host)}
    return Server(_name(u.fragment) or f"{host}:{port}", proto, host, port, link, outbound=ob)


def _vmess(link: str) -> Server:
    try:
        j = json.loads(_b64decode(link[len("vmess://"):]))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise _LinkError(f"vmess: {e}") from e
    host, port = j.get("add"), int(j.get("port") or 0)
    if not host or not port or not j.get("id"):
        raise _LinkError("vmess: нет add/port/id")
    net = j.get("net") or "tcp"
    q = {
        "type": net, "security": j.get("tls") or "none", "sni": j.get("sni"), "host": j.get("host"),
        "path": j.get("path"), "headerType": j.get("type"), "alpn": j.get("alpn"), "fp": j.get("fp"),
        "serviceName": j.get("path") if net == "grpc" else None,
    }
    q = {k: str(v) for k, v in q.items() if v}
    ob = {"protocol": "vmess", "settings": {"vnext": [{"address": host, "port": port, "users": [{
        "id": j["id"], "alterId": int(j.get("aid") or 0), "security": j.get("scy") or "auto",
    }]}]}, "streamSettings": _stream(q, host)}
    return Server(_name(j.get("ps") or "") or f"{host}:{port}", "vmess", host, port, link, outbound=ob)


def _userinfo(raw: str) -> tuple[str, str]:
    raw = unquote(raw)
    if ":" not in raw:
        raw = _b64decode(raw).decode()
    a, _, b = raw.partition(":")
    return a, b


def _shadowsocks(link: str) -> Server:
    body, _, frag = link[len("ss://"):].partition("#")
    body = body.split("?")[0].rstrip("/")
    if "@" not in body:
        body = _b64decode(body).decode()
    userinfo, _, hostport = body.rpartition("@")
    method, password = _userinfo(userinfo)
    u = urlsplit("//" + hostport)
    host, port = _hostport(u)
    ob = {"protocol": "shadowsocks", "settings": {"servers": [
        {"address": host, "port": port, "method": method, "password": password}]}}
    return Server(_name(frag) or f"{host}:{port}", "shadowsocks", host, port, link, outbound=ob)


def _socks_http(link: str, proto: str) -> Server:
    u = urlsplit(link)
    host, port = _hostport(u)
    srv: dict = {"address": host, "port": port}
    if u.username:
        user, pwd = (_userinfo(u.username) if u.password is None else (unquote(u.username), unquote(u.password)))
        srv["users"] = [{"user": user, "pass": pwd}]
    ob = {"protocol": proto, "settings": {"servers": [srv]}}
    if proto == "http" and link.startswith("https://"):
        ob["streamSettings"] = {"security": "tls", "tlsSettings": {"serverName": host}}
    return Server(_name(u.fragment) or f"{host}:{port}", proto, host, port, link, outbound=ob)


def subscription_url(line: str) -> str | None:
    """URL подписки, если строка — ссылка на подписку, а не на сервер.

    happ://add/<url> → <url>. http(s)://host/path без порта или с путём — подписка;
    ссылка http-прокси всегда вида http(s)://[user:pass@]host:port.
    """
    line = line.strip()
    if line.lower().startswith("happ://add/"):
        line = line[len("happ://add/"):]
    if not line.lower().startswith(("http://", "https://")):
        return None
    u = urlsplit(line)
    try:
        port = u.port
    except ValueError:
        return None
    if u.hostname and not u.username and (port is None or u.path.strip("/")):
        return line
    return None


def _parse_link(link: str) -> Server:
    link = link.strip()
    scheme = link.split("://", 1)[0].lower()
    try:
        if scheme in ("vless", "trojan"):
            return _vless_trojan(link, scheme)
        if scheme == "vmess":
            return _vmess(link)
        if scheme == "ss":
            return _shadowsocks(link)
        if scheme in ("socks", "socks5"):
            return _socks_http(link, "socks")
        if scheme in ("http", "https"):
            return _socks_http(link, "http")
    except UnicodeDecodeError as e:
        raise _LinkError(str(e)) from e
    raise _LinkError(f"неподдерживаемая схема: {scheme}")


def _main_outbound(cfg: dict) -> dict | None:
    for ob in cfg.get("outbounds", []):
        if ob.get("protocol") in _PROXY_PROTOCOLS:
            return ob
    return None


def _ob_address(ob: dict) -> tuple[str, int]:
    s = ob.get("settings") or {}
    node = (s.get("vnext") or s.get("servers") or [s])[0]
    return str(node.get("address", "")), int(node.get("port") or 0)


def _server_from_json(cfg: dict, index: int = 0) -> Server:
    ob = _main_outbound(cfg)
    if not ob:
        raise _LinkError("в JSON-конфиге нет proxy outbound")
    host, port = _ob_address(ob)
    raw = json.dumps(cfg, sort_keys=True, ensure_ascii=False)
    name = cfg.get("remarks") or f"json-{index + 1}"
    return Server(name, ob["protocol"], host, port, raw, config=cfg)


def parse_text(text: str) -> tuple[list[Server], list[str]]:
    """Тело подписки или вставленный текст → (серверы, ошибки).

    Поддерживается: xray-JSON (объект или массив конфигов), список ссылок, base64 списка ссылок.
    """
    text = text.strip().lstrip("﻿")
    if text[:1] in "[{":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            return [], [f"JSON: {e}"]
        configs = data if isinstance(data, list) else [data]
        servers, errors = [], []
        for i, cfg in enumerate(configs):
            try:
                servers.append(_server_from_json(cfg, i))
            except (_LinkError, AttributeError, TypeError, ValueError) as e:
                errors.append(f"JSON #{i + 1}: {e}")
        return servers, errors

    if "://" not in text:
        try:
            text = _b64decode(text).decode()
        except (_LinkError, UnicodeDecodeError):
            return [], ["не удалось распознать формат (не JSON, не ссылки, не base64)"]

    servers, errors = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "://" not in line:
            continue
        if line.startswith("happ://"):
            kind = line[len("happ://"):].split("/", 1)[0] or "…"
            errors.append(f"happ://{kind}/… пропущена: шифрованные и служебные ссылки Happ не поддерживаются")
            continue
        try:
            servers.append(_parse_link(line))
        except _LinkError as e:
            errors.append(f"{line[:40]}…: {e}")
    return servers, errors
