from __future__ import annotations

import hashlib
from dataclasses import dataclass, asdict

from common.parser.parse import _main_outbound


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


PROXY_PROTOCOLS = {"vless", "vmess", "trojan", "shadowsocks", "socks", "http", "hysteria", "wireguard"}
