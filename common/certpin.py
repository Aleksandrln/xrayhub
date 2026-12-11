"""Пин сертификата TLS-сервера, которому система не доверяет: pinnedPeerCertSha256 вместо удалённого в xray 26
allowInsecure."""
from __future__ import annotations

lazy import hashlib
lazy import socket
lazy import ssl


def untrusted_sha256(host: str, port: int, server_name: str, timeout: float = 5.0) -> str | None:
    """hex SHA-256 листового сертификата, если он не проходит проверку системными корнями и по имени server_name;
    None — сертификат доверенный, пин не нужен. OSError — нет TLS по TCP на этом порту (Hysteria2 — QUIC) или
    сервер недоступен. Соединение — напрямую, как у xray."""
    try:
        with socket.create_connection((host, port), timeout) as raw:
            ssl.create_default_context().wrap_socket(raw, server_hostname=server_name).close()
        return None
    except ssl.SSLCertVerificationError:
        pass
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout) as raw, \
            ctx.wrap_socket(raw, server_hostname=server_name) as tls:
        der = tls.getpeercert(binary_form=True)
    if not der:
        raise OSError("no certificate")
    return hashlib.sha256(der).hexdigest()
