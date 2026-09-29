"""Разбор share-ссылок (vless/vmess/trojan/ss/socks/http) и xray-JSON в Server."""
from __future__ import annotations

from urllib.parse import urlsplit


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
