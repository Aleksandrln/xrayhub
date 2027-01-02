"""Share-ссылки (vless/vmess/trojan/ss/socks/http/hysteria2/wireguard), тело подписки и xray-JSON → Server."""
from __future__ import annotations

import base64
import binascii
import json
from urllib.parse import parse_qs, unquote, urlsplit

from common.texts import T
from .errors import LinkError
from .models import Server, flatten, main_outbound, ob_address

# Виды масок finalmask, которые знает xray из сборки (deploy/config/cores.toml).
_MASKS = {
    "tcp": {"filter", "header-custom", "fragment", "sudoku", "xmc"},
    "udp": {"filter", "header-custom", "mkcp-legacy", "noise", "salamander", "sudoku", "xdns", "xicmp", "realm",
            "udphop"},
}


def _b64decode(s: str) -> bytes:
    s = "".join(s.split())
    s += "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s.replace("+", "-").replace("/", "_"))
    except (binascii.Error, ValueError) as e:
        raise LinkError(T.parse.bad_base64.format(error=e)) from e


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def _tls(q: dict, server_name: str | None) -> dict:
    """allowInsecure xray удалил: здесь он — пометка для пина при загрузке подписки (Server.insecure_tls), в конфиг
    ядра не попадает (engine.xray.config.fragment)."""
    return _clean({
        "serverName": server_name,
        "allowInsecure": (q.get("allowInsecure") or q.get("insecure")) in ("1", "true") or None,
        "fingerprint": q.get("fp"),
        "alpn": [a for a in (q.get("alpn") or "").split(",") if a],
        "pinnedPeerCertSha256": q.get("pcs") or q.get("pinSHA256"),
        "verifyPeerCertByName": q.get("vcn"),
    })


def _finalmask(text: str) -> dict:
    """Маскировка трафика из параметра fm: JSON блока finalmask. Вид маски проверяется здесь: xray с неизвестным не
    запускается, и общий процесс пинга не проверил бы ни одного сервера."""
    try:
        fm = json.loads(text)
    except json.JSONDecodeError as e:
        raise LinkError(T.parse.fm_json.format(error=e)) from e
    if not isinstance(fm, dict):
        raise LinkError(T.parse.fm_json.format(error=text[:40]))
    for net, known in _MASKS.items():
        masks = fm.get(net)
        if masks is None:
            continue
        if not isinstance(masks, list):
            raise LinkError(T.parse.fm_json.format(error=net))
        for mask in masks:
            kind = mask.get("type") if isinstance(mask, dict) else None
            if str(kind).lower() not in known:
                raise LinkError(T.parse.fm_mask.format(net=net, kind=kind))
    return fm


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
                raise LinkError(T.parse.xhttp_extra.format(error=e)) from e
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
        ss["tlsSettings"] = _tls(q, q.get("sni") or host)
    elif sec == "reality":
        if not q.get("pbk"):
            raise LinkError(T.parse.reality_pbk)
        ss["realitySettings"] = _clean({
            "serverName": q.get("sni"),
            "fingerprint": q.get("fp") or "chrome",
            "publicKey": q.get("pbk"),
            "shortId": q.get("sid"),
            "spiderX": q.get("spx"),
            "mldsa65Verify": q.get("pqv"),
        })
    if q.get("fm") and (fm := _finalmask(q["fm"])):
        ss["finalmask"] = fm
    return ss


def _query(url) -> dict:
    return {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}


def _hostport(url) -> tuple[str, int]:
    try:
        host, port = url.hostname, url.port
    except ValueError as e:
        raise LinkError(T.parse.port.format(error=e)) from e
    if not host or not port:
        raise LinkError(T.parse.no_address)
    return host, port


def _name(fragment: str) -> str:
    """Имя из #fragment. Happ-формат «имя?serverDescription=<base64>» → «имя · описание»."""
    name, _, desc = unquote(fragment).partition("?serverDescription=")
    if desc:
        try:
            desc = _b64decode(desc).decode().strip()
        except (LinkError, UnicodeDecodeError):
            desc = ""
    return f"{name} · {desc}" if desc else name


def _link_server(fragment: str, proto: str, host: str, port: int, link: str, ob: dict) -> Server:
    """Сервер ссылки; имени нет — адрес."""
    return Server(_name(fragment) or f"{host}:{port}", proto, host, port, link, outbound=ob)


def _vless_trojan(link: str, proto: str) -> Server:
    u = urlsplit(link)
    host, port = _hostport(u)
    q = _query(u)
    secret = unquote(u.username or "")
    if not secret:
        raise LinkError(T.parse.no_id)
    if proto == "vless":
        settings = _clean({"address": host, "port": port, "id": secret,
                           "encryption": q.get("encryption") or "none", "flow": q.get("flow")})
    else:
        settings = {"address": host, "port": port, "password": secret}
        q.setdefault("security", "tls")
    ob = {"protocol": proto, "settings": settings, "streamSettings": _stream(q, host)}
    return _link_server(u.fragment, proto, host, port, link, ob)


def _vmess(link: str) -> Server:
    try:
        j = json.loads(_b64decode(link[len("vmess://"):]))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise LinkError(f"vmess: {e}") from e
    host, port = j.get("add"), int(j.get("port") or 0)
    if not host or not port or not j.get("id"):
        raise LinkError(T.parse.vmess)
    net = j.get("net") or "tcp"
    q = {
        "type": net, "security": j.get("tls") or "none", "sni": j.get("sni"), "host": j.get("host"),
        "path": j.get("path"), "headerType": j.get("type"), "alpn": j.get("alpn"), "fp": j.get("fp"),
        "serviceName": j.get("path") if net == "grpc" else None,
    }
    q = {k: str(v) for k, v in q.items() if v}
    ob = {"protocol": "vmess", "settings": {
        "address": host, "port": port, "id": j["id"], "alterId": int(j.get("aid") or 0),
        "security": j.get("scy") or "auto",
    }, "streamSettings": _stream(q, host)}
    return _link_server(j.get("ps") or "", "vmess", host, port, link, ob)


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
    ob = {"protocol": "shadowsocks",
          "settings": {"address": host, "port": port, "method": method, "password": password}}
    return _link_server(frag, "shadowsocks", host, port, link, ob)


def _socks_http(link: str, proto: str) -> Server:
    u = urlsplit(link)
    host, port = _hostport(u)
    settings: dict = {"address": host, "port": port}
    if u.username:
        user, pwd = (_userinfo(u.username) if u.password is None else (unquote(u.username), unquote(u.password)))
        settings |= {"user": user, "pass": pwd}
    ob = {"protocol": proto, "settings": settings}
    if proto == "http" and link.startswith("https://"):
        ob["streamSettings"] = {"security": "tls", "tlsSettings": {"serverName": host}}
    return _link_server(u.fragment, proto, host, port, link, ob)


def _hysteria2(link: str) -> Server:
    """hysteria2://auth@host:port?sni=&obfs=salamander&obfs-password=&pinSHA256=. Из диапазона портов
    (перескок портов) берётся первый."""
    u = urlsplit(link)
    host = u.hostname
    hostport = u.netloc.rpartition("@")[2]
    port_s = hostport.rpartition(":")[2] if ":" in hostport and not hostport.endswith("]") else ""
    try:
        port = int(port_s.split(",")[0].split("-")[0]) if port_s else 443
    except ValueError as e:
        raise LinkError(T.parse.port.format(error=e)) from e
    if not host:
        raise LinkError(T.parse.no_address)
    q = _query(u)
    auth = unquote(u.netloc.rpartition("@")[0]) if "@" in u.netloc else ""
    ss: dict = {"network": "hysteria", "hysteriaSettings": _clean({"version": 2, "auth": auth}),
                "security": "tls", "tlsSettings": _tls(q, q.get("sni") or host)}
    if q.get("obfs") == "salamander":
        ss["finalmask"] = {"udp": [{"type": "salamander", "settings": {"password": q.get("obfs-password") or ""}}]}
    ob = {"protocol": "hysteria", "settings": {"version": 2, "address": host, "port": port}, "streamSettings": ss}
    return _link_server(u.fragment, "hysteria", host, port, link, ob)


def _wireguard(link: str) -> Server:
    """wireguard://<закрытый ключ>@host:port?publickey=&address=&reserved=&mtu=&presharedkey= (формат v2rayN)."""
    u = urlsplit(link)
    host, port = _hostport(u)
    q = _query(u)
    key = unquote(u.username or "")
    if not key or not q.get("publickey"):
        raise LinkError(T.parse.no_id)
    try:
        reserved = [int(x) for x in q.get("reserved", "").split(",") if x.strip()]
        mtu = int(q["mtu"]) if q.get("mtu") else None
    except ValueError as e:
        raise LinkError(f"wireguard: {e}") from e
    peer = _clean({"publicKey": q["publickey"], "preSharedKey": q.get("presharedkey"), "endpoint": f"{host}:{port}"})
    settings = _clean({
        "secretKey": key,
        "address": [a.strip() for a in (q.get("address") or "").split(",") if a.strip()],
        "peers": [peer], "mtu": mtu, "reserved": reserved,
    })
    ob = {"protocol": "wireguard", "settings": settings}
    return _link_server(u.fragment, "wireguard", host, port, link, ob)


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
        if scheme in ("hysteria2", "hy2"):
            return _hysteria2(link)
        if scheme in ("wireguard", "wg"):
            return _wireguard(link)
    except UnicodeDecodeError as e:
        raise LinkError(str(e)) from e
    raise LinkError(T.parse.scheme.format(scheme=scheme))


def _server_from_json(cfg: dict, index: int = 0) -> Server:
    ob = main_outbound(cfg)
    if not ob:
        raise LinkError(T.parse.no_outbound)
    raw = json.dumps(cfg, sort_keys=True, ensure_ascii=False)
    flatten(cfg["outbounds"])
    host, port = ob_address(ob)
    name = cfg.get("remarks") or f"json-{index + 1}"
    return Server(name, ob["protocol"], host, port, raw, config=cfg)


def _parse_json(text: str) -> tuple[list[Server], list[str]]:
    """xray-JSON: объект или массив конфигов."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return [], [f"JSON: {e}"]
    servers, errors = [], []
    for i, cfg in enumerate(data if isinstance(data, list) else [data]):
        try:
            servers.append(_server_from_json(cfg, i))
        except (LinkError, AttributeError, TypeError, ValueError) as e:
            errors.append(f"JSON #{i + 1}: {e}")
    return servers, errors


def _parse_links(text: str) -> tuple[list[Server], list[str]]:
    """Ссылки по строкам; пустые строки, комментарии и строки без «://» пропускаются."""
    servers, errors = [], []
    for line in map(str.strip, text.splitlines()):
        if line.startswith("#") or "://" not in line:
            continue
        if line.startswith("happ://"):
            kind = line[len("happ://"):].split("/", 1)[0] or "…"
            errors.append(T.parse.happ.format(kind=kind))
            continue
        try:
            servers.append(_parse_link(line))
        except LinkError as e:
            errors.append(f"{line[:40]}…: {e}")
    return servers, errors


def parse_text(text: str) -> tuple[list[Server], list[str]]:
    """Тело подписки или вставленный текст → (серверы, ошибки).

    Поддерживается: xray-JSON (объект или массив конфигов), список ссылок, base64 списка ссылок.
    """
    text = text.strip().lstrip("\ufeff")
    if text[:1] in "[{":
        return _parse_json(text)
    if "://" not in text:
        try:
            text = _b64decode(text).decode()
        except (LinkError, UnicodeDecodeError):
            return [], [T.parse.unknown_format]
    return _parse_links(text)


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
