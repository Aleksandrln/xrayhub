"""Загрузка подписки: системный прокси → напрямую → порт работающей группы."""
import http.server
import threading

import pytest

from app.services import loader
from app.state.models import Subscription
from common import fetch
from common.texts import T


class _Proxy(http.server.BaseHTTPRequestHandler):
    """HTTP-прокси: на GET с полным URL отвечает этим URL."""
    def do_GET(self):
        body = self.path.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_fetch_system_proxy(monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Proxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{server.server_address[1]}")
        monkeypatch.delenv("no_proxy", raising=False)
        monkeypatch.delenv("NO_PROXY", raising=False)
        assert fetch.system_proxy("http://sub.invalid/x") and not fetch.system_proxy("ftp://sub.invalid/x")
        assert fetch.fetch("http://sub.invalid/x", lambda body, h: body) == "http://sub.invalid/x"
        with pytest.raises(OSError):   # в обход прокси: имя не резолвится
            fetch.fetch("http://sub.invalid/x", lambda body, h: body, timeout=2, proxy=False)
        monkeypatch.setenv("no_proxy", "sub.invalid")
        assert not fetch.system_proxy("http://sub.invalid/x")
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def run(monkeypatch):
    """run(ответы по путям, системный прокси, порт группы) → (результат или исключение, пути, события)."""
    def go(answers: dict, has_proxy: bool, port: int):
        tried, events = [], []

        def fake_fetch(url, parse, headers, proxy=True, port=0):
            way = f"port {port}" if port else "proxy" if proxy and has_proxy else "direct"
            tried.append(way)
            if isinstance(r := answers.get(way, OSError(f"{way} down")), Exception):
                raise r
            return r

        monkeypatch.setattr(loader, "fetch", fake_fetch)
        monkeypatch.setattr(loader, "system_proxy", lambda url: has_proxy)
        ld = loader.Loader(None, lambda *e: events.append(e), lambda: None, lambda: port)
        try:
            got = ld._fetch(Subscription(id="s", name="S", url="https://sub.test/"))
        except Exception as e:
            got = e
        finally:
            ld.close()
        return got, tried, events
    return go


def test_fallback_order(run):
    got, tried, events = run({"port 7000": "ok"}, True, 7000)
    assert got == "ok" and tried == ["proxy", "direct", "port 7000"]
    (event,) = events
    assert T.subs.via_port.format(port=7000) in event[1] and "proxy down" in event[1] and "direct down" in event[1]

    got, tried, events = run({"proxy": "ok"}, True, 7000)
    assert got == "ok" and tried == ["proxy"] and not events

    got, tried, _ = run({"direct": "ok"}, False, 0)
    assert got == "ok" and tried == ["direct"]


def test_fallback_failures(run):
    got, tried, _ = run({}, False, 7000)
    assert isinstance(got, OSError) and tried == ["direct", "port 7000"] and "port 7000 down" in str(got)

    got, tried, _ = run({"proxy": fetch.HttpStatus(403, "Forbidden")}, True, 7000)
    assert isinstance(got, fetch.HttpStatus) and tried == ["proxy"]   # ответ с кодом — без повтора

    got, tried, _ = run({"direct": ValueError("bad url")}, False, 7000)
    assert isinstance(got, ValueError) and tried == ["direct"]
