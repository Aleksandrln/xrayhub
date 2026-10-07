"""Server: сервер из ссылки (xray outbound) или из xray-JSON подписки (полный конфиг)."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass

_PROXY_PROTOCOLS = {"vless", "vmess", "trojan", "shadowsocks", "socks", "http", "hysteria", "wireguard"}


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
    def key(self) -> str:
        """Протокол, адрес, порт и пользователь: не меняются, когда подписка переименовывает сервер или меняет
        параметры транспорта (а с ними raw и id)."""
        ob = self.outbound or main_outbound(self.config or {}) or {}
        return f"{self.protocol}|{self.address}|{self.port}|{_user(ob.get('settings') or {})}"

    @property
    def hosts(self) -> set[str]:
        """Адреса серверов всех proxy outbounds (у xray-JSON их может быть несколько: цепочки, балансировщики)."""
        obs = (self.config or {}).get("outbounds", []) if self.config else [self.outbound or {}]
        return {str(node.get("address")) for ob in obs if ob.get("protocol") in _PROXY_PROTOCOLS
                for node in _nodes(ob.get("settings") or {}) if node.get("address")}

    @property
    def label(self) -> str:
        """Строка вида 'VLESS / XHTTP / REALITY'."""
        ob = self.outbound or main_outbound(self.config or {})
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


def _nodes(settings: dict) -> list[dict]:
    """Серверы outbound: vnext, servers или сами settings (новый формат без них)."""
    return settings.get("vnext") or settings.get("servers") or [settings]


def _user(settings: dict) -> str:
    """uuid или пароль первого пользователя outbound."""
    node = _nodes(settings)[0]
    user = (node.get("users") or [node])[0]
    return str(user.get("id") or user.get("password") or user.get("user") or "")


def main_outbound(cfg: dict) -> dict | None:
    """Первый proxy outbound xray-конфига."""
    for ob in cfg.get("outbounds", []):
        if ob.get("protocol") in _PROXY_PROTOCOLS:
            return ob
    return None
