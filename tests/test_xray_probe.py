"""probe: свой клиент HTTP-прокси и Pings (xray подменён)."""
import base64
import contextlib
import socket
import threading
import uuid

import pytest

from common import loopback
from common.parser.models import Server
from engine.xray import probe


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
    assert isinstance(probe.Pings._delay_ms(p.port, "http://example.com/generate_204?a=1", timeout=2), int)
    assert p.request.startswith(b"GET http://example.com/generate_204?a=1 HTTP/1.1\r\nHost: example.com\r\n")


@pytest.mark.parametrize("reply", [b"HTTP/1.1 503 Service Unavailable\r\n\r\n", b"garbage\r\n", b"", None])
def test_delay_unavailable(proxy, reply):
    assert probe.Pings._delay_ms(proxy(reply).port, "http://example.com/", timeout=2) is None


def test_delay_https_connect_refused(proxy):
    p = proxy(b"HTTP/1.1 503 Service Unavailable\r\n\r\n")
    assert probe.Pings._delay_ms(p.port, "https://example.com/generate_204", timeout=2) is None
    assert p.request == b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n"


def test_port_password(proxy, monkeypatch):
    """Пароль — только порту: HTTPS — в CONNECT, HTTP — в самом запросе; напрямую не отправляется."""
    monkeypatch.setattr(loopback, "port_headers", {})
    loopback.use_port_auth(("xrayhub", "s:1"))
    auth = b"Proxy-Authorization: Basic " + base64.b64encode(b"xrayhub:s:1") + b"\r\n"
    https, plain, direct = (proxy(b"HTTP/1.1 503 x\r\n\r\n") for _ in range(3))
    probe.check_url("https://example.com/", https.port, timeout=2)
    probe.check_url("http://example.com/", plain.port, timeout=2)
    probe.check_url(f"http://127.0.0.1:{direct.port}/", timeout=2)
    assert auth in https.request and auth in plain.request and b"Proxy-Auth" not in direct.request
    with loopback.proxied_get(proxy(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n").port, "http://example.com/",
                              {}, 2) as r:
        assert r.status == 200


def test_delay_port_closed():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert probe.Pings._delay_ms(port, "http://example.com/", timeout=1) is None


def test_check_url_direct(proxy):
    """Без порта — запрос к самому хосту URL: путь без схемы; код и ошибка — в итоге."""
    p = proxy(b"HTTP/1.1 404 Not Found\r\n\r\n")
    r = probe.check_url(f"http://127.0.0.1:{p.port}/x?a=1", timeout=2)
    assert (r.ms, r.code, r.error) == (None, 404, "")
    assert p.request.startswith(b"GET /x?a=1 HTTP/1.1\r\nHost: 127.0.0.1:")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    r = probe.check_url(f"http://127.0.0.1:{port}/", timeout=1)
    assert r.ms is None and r.code == 0 and r.error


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
    monkeypatch.setattr(probe.Pings, "_delay_ms", staticmethod(lambda port, url: port))
    return _FakeXray


def test_check(inline_pool, fake_xray):
    events = []
    pings = probe.Pings(lambda *e: events.append(e))
    good, bad = _server("a"), _server("b", ok=False)
    pings.check([good, bad], "xray", url="http://probe/204", done=lambda checked: events.append(("done", checked)))
    (config,) = fake_xray.configs
    (ib,) = config["inbounds"]
    assert pings.ms == {bad.id: None, good.id: ib["port"]}
    assert events.count(("ping", good.id)) == 2   # «идёт проверка», затем результат
    assert events[-1] == ("done", True)            # после всех результатов
    assert config["burstObservatory"]["pingConfig"]["destination"] == "http://probe/204"


def test_check_through_ports(inline_pool, fake_xray):
    """Сервер на порту ядра — через этот порт, без временного xray; остальные — во временном."""
    pings = probe.Pings(lambda *e: None)
    a, b = _server("a"), _server("b")
    pings.check([a], "xray", ports={a.id: 12334})
    assert fake_xray.configs == [] and pings.ms == {a.id: 12334}
    pings.check([a, b], "xray", ports={a.id: 12334})
    (config,) = fake_xray.configs
    (ib,) = config["inbounds"]
    assert pings.ms == {a.id: 12334, b.id: ib["port"]}


def test_check_error_is_event(fake_xray, monkeypatch):
    def fail(port, url):
        raise RuntimeError("bug")
    monkeypatch.setattr(probe.Pings, "_delay_ms", staticmethod(fail))
    done, events = threading.Event(), []

    def post_event(*e):
        events.append(e)
        if e[0] == "error":
            done.set()
    probe.Pings(post_event).check([_server("a")], "xray")
    assert done.wait(5) and events[-1] == ("error", "RuntimeError: bug")


def test_check_xray_not_started(inline_pool, fake_xray, monkeypatch):
    """xray не запустился: ошибка, у серверов вне портов — прежние значения, сервер на порту проверяется."""

    def fail(self, config):
        raise OSError("нет xray")
    monkeypatch.setattr(fake_xray, "start", fail)
    events = []
    pings = probe.Pings(lambda *e: events.append(e))
    a, b, c = _server("a"), _server("b"), _server("c")
    pings.ms[b.id] = 90
    pings.check([a, b, c], "xray", done=lambda checked: events.append(("done", checked)), ports={a.id: 12334})
    assert pings.ms == {a.id: 12334, b.id: 90}
    assert ("error", "не удалось запустить xray: нет xray") in events and events[-1] == ("done", False)


def test_auto_check_keeps_ping(fake_xray, monkeypatch):
    """Автоматическая проверка: прежний пинг виден до нового, по одному событию на сервер; xray не запустился —
    пинг прежний. Проверка кнопкой пинг сбрасывает."""
    events, seen = [], []
    pings = probe.Pings(lambda *e: events.append(e))
    a, b, c = _server("a"), _server("b"), _server("c")
    old = pings.ms = {a.id: 90, b.id: None}
    monkeypatch.setattr(probe.Pings, "_delay_ms", staticmethod(lambda port, url: seen.append(dict(pings.ms)) or 5))
    try:
        with monkeypatch.context() as m:
            m.setattr(fake_xray, "start", lambda self, config: (_ for _ in ()).throw(OSError("нет xray")))
            assert not pings.check_now([a, b, c], "xray", "http://x/", {}) and pings.ms == old == {a.id: 90, b.id: None}
        events.clear()
        assert pings.check_now([a, b, c], "xray", "http://x/", {})
        assert not any(-1 in ms.values() for ms in seen) and len(seen) == 3
        assert pings.ms == {a.id: 5, b.id: 5, c.id: 5} and len(events) == 3
        done = threading.Event()
        pings.check([a], "xray", done=lambda checked: done.set())
        assert done.wait(5) and seen[-1][a.id] == -1
    finally:
        pings.close()


def test_check_urls_way_not_opened(monkeypatch):
    """Путь, который не открылся, — ошибка на своём месте; остальные проверяются."""
    @contextlib.contextmanager
    def broken():
        raise OSError("порт не открылся")
        yield
    monkeypatch.setattr(probe, "check_url", lambda url, port: probe.UrlCheck(port, 204))
    pings = probe.Pings(lambda *a: None)
    try:
        results = pings.check_urls("http://x/", [contextlib.nullcontext(0), broken(), contextlib.nullcontext(7)])
    finally:
        pings.close()
    assert results == [probe.UrlCheck(0, 204), probe.UrlCheck(None, 0, "порт не открылся"), probe.UrlCheck(7, 204)]


@pytest.mark.parametrize("url, address", [
    ("http://a.com/x?y", b"\0\x50\2\5a.com"), ("http://a.com:8080", b"\x1f\x90\2\5a.com"),
    ("http://1.2.3.4", b"\0\x50\1\1\2\3\4"), ("http://[::1]:81", b"\0\x51\3" + bytes(15) + b"\1"),
    ("https://a.com", b"\x01\xbb\2\5a.com"),
])
def test_hub_answers(url, address):
    """Заголовок VLESS и первые данные; ответ — только данные после двух байт заголовка."""
    user = loopback.user_id("s", "app-g")
    for reply, answered in ((b"\0\0HTTP/1.1 502 Bad", True), (b"\0\0", False), (None, False)):
        got = []
        with socket.create_server(("127.0.0.1", 0)) as hub:
            def serve():
                conn, _ = hub.accept()
                with conn:
                    got.append(conn.recv(65536))
                    if reply:
                        conn.sendall(reply)
            t = threading.Thread(target=serve, daemon=True)
            t.start()
            assert probe.hub_answers(url, hub.getsockname()[1], user, timeout=3) is answered
            t.join(3)
        head = b"\0" + uuid.UUID(user).bytes + b"\0\1" + address
        assert got[0].startswith(head)
        assert got[0][len(head):].startswith(b"\x16\3" if url.startswith("https") else b"GET /")


def test_hub_answers_slow():
    """Ответа нет дольше срока — slow вызван один раз, ответ после него засчитан."""
    with socket.create_server(("127.0.0.1", 0)) as hub:
        conns, late = [], []

        def slow():
            late.append(1)
            conns[0].sendall(b"\0\0HTTP/1.1 200")
        t = threading.Thread(target=lambda: conns.append(hub.accept()[0]), daemon=True)
        t.start()
        assert probe.hub_answers("http://a.com", hub.getsockname()[1], loopback.user_id("s", "x"), 3, (0.2, slow))
        t.join(3)
        conns[0].close()
    assert late == [1]


def test_hub_answers_no_hub():
    assert not probe.hub_answers("http://a.com", loopback.free_port(), loopback.user_id("s", "x"), timeout=1)
    assert not probe.hub_answers("http://" + "a" * 70 + ".com", 1, loopback.user_id("s", "x"))   # адрес не тот
