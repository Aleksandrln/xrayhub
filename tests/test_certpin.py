"""Пин самоподписанного сертификата вместо allowInsecure: certpin и загрузка подписки."""
import hashlib
import shutil
import socket
import ssl
import subprocess
import threading

import pytest

from app.services import loader
from common import certpin
from common.parser.parse import parse_text

LINK = "vless://u@{host}:{port}?type=ws&security=tls&sni=test.local&allowInsecure=1#{name}"


@pytest.mark.skipif(not shutil.which("openssl"), reason="нужен openssl")
def test_untrusted_sha256(tmp_path):
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                    "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=test.local"],
                   check=True, capture_output=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    srv = socket.create_server(("127.0.0.1", 0))

    def serve():
        for _ in range(2):
            c, _ = srv.accept()
            try:
                ctx.wrap_socket(c, server_side=True).close()
            except (ssl.SSLError, OSError):
                c.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    assert certpin.untrusted_sha256("127.0.0.1", srv.getsockname()[1], "test.local") == hashlib.sha256(der).hexdigest()
    t.join(5)
    srv.close()


def test_pin(monkeypatch):
    answers = {"a.com": "aa", "b.com": None, "c.com": OSError("refused")}

    def fake(host, port, name):
        if isinstance(r := answers[host], Exception):
            raise r
        return r

    monkeypatch.setattr(certpin, "untrusted_sha256", fake)
    text = "\n".join(LINK.format(host=h, port=443, name=h) for h in answers) + "\nvless://u@d.com:443?security=tls#d"
    old = parse_text(text)[0]
    old[0].outbound["streamSettings"]["tlsSettings"]["pinnedPeerCertSha256"] = "00"
    servers = parse_text(text)[0]
    pins = loader._pin(servers, old)
    assert (pins.pinned, pins.failed, pins.changed) == (["a.com"], ["c.com"], ["a.com"])
    tls = [s.outbound["streamSettings"]["tlsSettings"] for s in servers]
    assert tls[0] == {"serverName": "test.local", "pinnedPeerCertSha256": "aa"}
    assert tls[1] == {"serverName": "test.local"}       # доверенный: пин не нужен
    assert tls[2]["allowInsecure"]                        # повтор при следующей загрузке
    assert loader._pin(servers, servers).pinned == []     # уже закреплённые не трогаются


def test_pin_kept_when_unreachable(monkeypatch):
    """Сертификат получить не удалось — остаётся прежний пин того же адреса, и у переименованного сервера."""
    def fake(*key):
        raise OSError("refused")

    monkeypatch.setattr(certpin, "untrusted_sha256", fake)
    old = parse_text(LINK.format(host="a.com", port=443, name="a 10GB"))[0]
    tls = old[0].outbound["streamSettings"]["tlsSettings"]
    tls.pop("allowInsecure")
    tls["pinnedPeerCertSha256"] = "aa"
    servers = parse_text(LINK.format(host="a.com", port=443, name="a 9GB"))[0]
    pins = loader._pin(servers, old)
    assert (pins.failed, pins.changed) == ([], []) and servers[0].outbound["streamSettings"]["tlsSettings"] == tls
