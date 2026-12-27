"""common/fetch.py: запросы через системный прокси, порт группы (локальный HTTP-прокси) и напрямую, порядок путей."""
import contextlib
import hashlib
import http.server
import threading

import pytest

from common import fetch
from common.texts import T


class _Proxy(http.server.BaseHTTPRequestHandler):
    """HTTP-прокси: запрос — с абсолютным URL; a.test → 302 на b.test, b.test → тело, sub.invalid → сам
    URL, остальное — 404."""
    seen: list[str] = []

    def do_GET(self):
        self.seen.append(self.path)
        if self.path == "http://a.test/file":
            self.send_response(302)
            self.send_header("Location", "http://b.test/file")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = {"http://b.test/file": b"payload" * 1000, "http://sub.invalid/x": self.path.encode()}.get(self.path, b"")
        self.send_response(200 if body else 404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def proxy():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Proxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Proxy.seen = []
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_fetch_system_proxy(proxy, monkeypatch):
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{proxy}")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert fetch._system_proxy("http://sub.invalid/x") and not fetch._system_proxy("ftp://sub.invalid/x")
    assert fetch.fetch("http://sub.invalid/x", lambda body, h: body) == "http://sub.invalid/x"
    with pytest.raises(OSError):   # в обход прокси: имя не резолвится
        fetch.fetch("http://sub.invalid/x", lambda body, h: body, timeout=2, proxy=False)
    monkeypatch.setenv("no_proxy", "sub.invalid")
    assert not fetch._system_proxy("http://sub.invalid/x")


def test_fetch_via_port(proxy, tmp_path, monkeypatch):
    """Через порт — все запросы, в том числе после переадресации на другой хост, NO_PROXY не мешает;
    код не 2xx и нет связи — OSError."""
    monkeypatch.setenv("NO_PROXY", "*")
    progress = []
    got = fetch.download("http://a.test/file", tmp_path / "f", lambda *a: progress.append(a), port=proxy)
    assert got == hashlib.sha256(b"payload" * 1000).hexdigest() and progress[-1] == (7000, 7000)
    assert _Proxy.seen == ["http://a.test/file", "http://b.test/file"]
    assert fetch.fetch("http://b.test/file", lambda body, h: (len(body), h["Content-Length"]), port=proxy) == \
        (7000, "7000")
    with pytest.raises(fetch.HttpStatus, match="404") as e:
        fetch.fetch("http://c.test/", lambda body, h: body, port=proxy)
    assert e.value.status == 404
    with pytest.raises(OSError) as e:
        fetch.fetch("http://b.test/file", lambda body, h: body, port=1, timeout=2)
    assert not isinstance(e.value, fetch.HttpStatus)


def test_fetch_direct_status(proxy, monkeypatch):
    """Напрямую (urllib): код не 2xx — тоже HttpStatus."""
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    with pytest.raises(fetch.HttpStatus) as e:
        fetch.fetch(f"http://127.0.0.1:{proxy}/missing", lambda body, h: body)
    assert e.value.status == 404


@pytest.fixture
def run(monkeypatch):
    """run(ответы по путям, системный прокси, порт группы) → (результат или исключение, пути, on_fallback)."""
    def go(answers: dict, has_proxy: bool, port: int):
        tried, fallbacks = [], []

        def call(url, arg, proxy=True, port=0):
            way = f"port {port}" if port else "proxy" if proxy and has_proxy else "direct"
            tried.append(way)
            if isinstance(r := answers.get(way, OSError(f"{way} down")), Exception):
                raise r
            return r

        monkeypatch.setattr(fetch, "_system_proxy", lambda url: has_proxy)
        try:
            got = fetch.any_way(call, "https://sub.test/", "arg",
                                group_port=lambda: contextlib.nullcontext(port) if port else None,
                                on_fallback=lambda *a: fallbacks.append(a))
        except Exception as e:
            got = e
        return got, tried, fallbacks
    return go


def test_fallback_order(run):
    got, tried, fallbacks = run({"port 7000": "ok"}, True, 7000)
    assert got == "ok" and tried == ["proxy", "direct", "port 7000"]
    ((way, errors),) = fallbacks
    assert way == T.fetch.via_group and "proxy down" in errors and "direct down" in errors

    got, tried, fallbacks = run({"proxy": "ok"}, True, 7000)
    assert got == "ok" and tried == ["proxy"] and not fallbacks

    got, tried, _ = run({"direct": "ok"}, False, 0)
    assert got == "ok" and tried == ["direct"]


def test_fallback_failures(run):
    got, tried, _ = run({}, False, 7000)
    assert isinstance(got, OSError) and tried == ["direct", "port 7000"] and "port 7000 down" in str(got)

    got, tried, _ = run({"proxy": fetch.HttpStatus(403, "Forbidden")}, True, 7000)
    assert isinstance(got, fetch.HttpStatus) and tried == ["proxy"]   # ответ с кодом — без повтора

    got, tried, _ = run({"direct": ValueError("bad url")}, False, 7000)
    assert isinstance(got, ValueError) and tried == ["direct"]
