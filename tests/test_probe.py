"""probe: свой клиент HTTP-прокси и пакетный пинг (xray подменён)."""
import socket
import threading

import pytest

from xrayhub.engine import probe
from xrayhub.servers.links import Server


class _FakeProxy:
    """Принимает одно соединение, запоминает запрос и отвечает `reply` (None — закрыть без ответа)."""

    def __init__(self, reply: bytes | None) -> None:
        self.reply, self.request = reply, b""
        self._sock = socket.create_server(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        conn, _ = self._sock.accept()
        with conn:
            while b"\r\n\r\n" not in self.request:
                chunk = conn.recv(1024)
                if not chunk:
                    break
                self.request += chunk
            if self.reply is not None:
                conn.sendall(self.reply)

    def close(self) -> None:
        self._thread.join(2)
        self._sock.close()


@pytest.fixture
def proxy():
    made = []

    def make(reply):
        made.append(_FakeProxy(reply))
        return made[-1]
    yield make
    for p in made:
        p.close()


def test_delay_http_ok(proxy):
    p = proxy(b"HTTP/1.1 204 No Content\r\n\r\n")
    assert isinstance(probe.delay_ms(p.port, "http://example.com/generate_204?a=1", timeout=2), int)
    assert p.request.startswith(b"GET http://example.com/generate_204?a=1 HTTP/1.1\r\nHost: example.com\r\n")


@pytest.mark.parametrize("reply", [b"HTTP/1.1 503 Service Unavailable\r\n\r\n", b"garbage\r\n", b"", None])
def test_delay_unavailable(proxy, reply):
    assert probe.delay_ms(proxy(reply).port, "http://example.com/", timeout=2) is None


def test_delay_https_connect_refused(proxy):
    p = proxy(b"HTTP/1.1 503 Service Unavailable\r\n\r\n")
    assert probe.delay_ms(p.port, "https://example.com/generate_204", timeout=2) is None
    assert p.request == b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n"


def test_delay_port_closed():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert probe.delay_ms(port, "http://example.com/", timeout=1) is None


def _server(name: str, ok: bool = True) -> Server:
    ob = {"protocol": "freedom", "settings": {}} if ok else None
    return Server(name, "vless", "h", 1, raw=name, outbound=ob)


class _FakeXray:
    configs: list[dict] = []

    def __init__(self, exe: str) -> None:
        pass

    def start(self, config: dict) -> None:
        self.configs.append(config)

    def wait_until(self, check, timeout, interval) -> bool:
        return True

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass


@pytest.fixture
def fake_xray(monkeypatch):
    _FakeXray.configs = []
    monkeypatch.setattr(probe, "Xray", _FakeXray)
    monkeypatch.setattr(probe, "delay_ms", lambda port, url: port)
    return _FakeXray


def test_ping_servers(fake_xray):
    good, bad = _server("a"), _server("b", ok=False)
    results = {}
    probe.ping_servers("xray", [good, bad], results.__setitem__, url="http://probe/204")
    (config,) = fake_xray.configs
    (ib,) = config["inbounds"]
    assert results == {bad.id: None, good.id: ib["port"]}
    assert config["burstObservatory"]["pingConfig"]["destination"] == "http://probe/204"


def test_ping_servers_callback_error_propagates(fake_xray):
    def on_result(sid, ms):
        raise RuntimeError("gui bug")
    with pytest.raises(RuntimeError, match="gui bug"):
        probe.ping_servers("xray", [_server("a")], on_result)
