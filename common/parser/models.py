"""Server: сервер из ссылки (xray outbound) или из xray-JSON подписки (полный конфиг)."""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field

_PROXY_PROTOCOLS = {"vless", "vmess", "trojan", "shadowsocks", "socks", "http", "hysteria", "wireguard", "masque"}
_NESTED = {"vless", "vmess", "trojan", "shadowsocks", "socks", "http"}  # у них был вложенный вид settings (flatten)


def flatten(outbounds: list[dict]) -> None:
    """Сервер и пользователь — из settings.vnext и settings.servers прямо в settings: вложенный вид xray 26.12.22
    удалил, но панели ещё отдают его в xray-JSON подписок."""
    for ob in outbounds:
        settings = ob.get("settings") or {}
        if ob.get("protocol") in _NESTED and (nodes := settings.get("vnext") or settings.get("servers")):
            node = nodes[0]
            user = (node.get("users") or [{}])[0]
            ob["settings"] = {k: v for k, v in (node | user | settings).items()
                              if k not in ("vnext", "servers", "users")}


def _user(settings: dict) -> str:
    """uuid, пароль или логин пользователя outbound."""
    return str(settings.get("id") or settings.get("password") or settings.get("user") or "")


def ob_address(ob: dict) -> tuple[str, int]:
    """Адрес и порт сервера outbound."""
    s = ob.get("settings") or {}
    if ob.get("protocol") == "wireguard":
        host, _, port = ((s.get("peers") or [{}])[0].get("endpoint") or "").rpartition(":")
        return host.strip("[]"), int(port) if port.isdigit() else 0
    return str(s.get("address", "")), int(s.get("port") or 0)


def ob_tls(ob: dict) -> dict:
    """tlsSettings outbound; нет — пустой словарь, не связанный с ob."""
    return (ob.get("streamSettings") or {}).get("tlsSettings") or {}


def main_outbound(cfg: dict) -> dict | None:
    """Первый proxy outbound xray-конфига."""
    for ob in cfg.get("outbounds", []):
        if ob.get("protocol") in _PROXY_PROTOCOLS:
            return ob
    return None


@dataclass
class Server:
    name: str
    protocol: str                 # протокол для отображения; "json" не используется — см. is_json
    address: str
    port: int
    raw: str                      # исходная ссылка или JSON-строка
    outbound: dict | None = None  # для ссылок: готовый xray outbound
    config: dict | None = None    # для xray-JSON из подписки: полный конфиг
    source: str = "manual"        # id подписки или "manual"
    # Выдаётся при разборе; при обновлении подписки тот же сервер получает прежний id (Catalog.set_servers).
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    gone: bool = False            # в подписке его больше нет, но он рабочий в группе (Catalog.set_servers)

    @property
    def is_json(self) -> bool:
        return self.config is not None

    @property
    def outbounds(self) -> list[dict]:
        """Outbound ссылки или все outbounds xray-JSON."""
        return [self.outbound] if self.outbound else (self.config or {}).get("outbounds") or []

    @property
    def key(self) -> str:
        """Протокол, адрес, порт и пользователь: не меняются, когда подписка переименовывает сервер или меняет
        параметры транспорта (а с ними raw)."""
        ob = self.outbound or main_outbound(self.config or {}) or {}
        return f"{self.protocol}|{self.address}|{self.port}|{_user(ob.get('settings') or {})}"

    @property
    def label(self) -> str:
        """Строка вида 'VLESS / XHTTP / REALITY'."""
        ob = self.outbound or main_outbound(self.config or {})
        parts = [self.protocol.upper()]
        if ob and self.protocol != "wireguard":  # у WireGuard нет транспорта и TLS
            ss = ob.get("streamSettings") or {}
            parts.append((ss.get("network") or "raw").upper())
            parts.append((ss.get("security") or "none").upper())
        if self.config and self.config.get("routing", {}).get("balancers"):
            parts.append("BALANCER")
        return " / ".join(parts)

    def insecure_tls(self) -> list[tuple[dict, str, int]]:
        """(tlsSettings, адрес, порт) outbounds с allowInsecure без пина — их пинует загрузка подписки."""
        out = []
        for ob in self.outbounds:
            tls = ob_tls(ob)
            if tls.get("allowInsecure") and not tls.get("pinnedPeerCertSha256"):
                out.append((tls, *ob_address(ob)))
        return out

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Server":
        srv = cls(**d)
        flatten(srv.outbounds)  # временно, убрать в 0.5: серверы, сохранённые XrayHub 0.2 и раньше
        return srv
