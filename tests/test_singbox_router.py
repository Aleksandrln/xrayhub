"""Router, SingBox и RemoteRouter (посредник) на имитации sing-box (скрипт python): проверка конфига,
запуск, Clash API, остановка."""
import json
import re
import socket
import sys
import time
from pathlib import Path

import pytest

from app.services import tun
from app.state.models import Settings
from common.runtime import guard, helper
from common.runtime.models import Executable
from common.runtime.process import Process
from common.loopback import free_port
from common.texts import T
from engine.singbox import config as singbox_config
from engine.singbox.remote import RemoteRouter
from engine.singbox.layout import DIRECT, Layout
from engine.singbox.router import Router
from engine.status import State, Status

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="имитация — скрипт с shebang")

_FAKE = '''#!{python}
import json, sys, http.server
args = sys.argv[1:]
cfg = json.load(open(args[args.index("-c") + 1]))
if args[0] == "check":
    if cfg["route"]["final"] != "direct":
        print("FATAL[0000] bad final", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
api = cfg["experimental"]["clash_api"]
port, secret = int(api["external_controller"].rsplit(":", 1)[1]), api["secret"]
conns = [{{"id": "c1"}}, {{"id": "c2"}}]
class H(http.server.BaseHTTPRequestHandler):
    def _reply(self, body):
        ok = self.headers.get("Authorization") == "Bearer " + secret
        data = json.dumps(body if ok else {{}}).encode()
        self.send_response(200 if ok else 401)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        self._reply({{"version": "fake"}} if self.path == "/version" else {{"connections": conns, "uploadTotal": 1}})
    def do_DELETE(self):
        global conns
        cid = self.path.rsplit("/", 1)[1]
        conns = [c for c in conns if cid not in ("connections", c["id"])]
        self._reply({{}})
    def log_message(self, *a):
        pass
print("started", flush=True)
http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


@pytest.fixture
def router(tmp_path):
    exe = tmp_path / "sing-box"
    exe.write_text(_FAKE.format(python=sys.executable))
    exe.chmod(0o755)
    events = []
    r = Router(str(exe), tmp_path / "cfg" / "sing-box.json", lambda kind, data: events.append((kind, data)))
    yield r, events, tmp_path
    r.stop()


def _config(final=DIRECT):
    c = singbox_config.config(Layout(1, "g", free_port(), "pw"), ["xray"], free_port(), "secret")
    c["route"]["final"] = final
    return c


def _states(events):
    return [d["state"] for k, d in events if k == "state"]


def test_start_api_and_stop(router):
    r, events, tmp = router
    cfg = _config()
    r.apply(cfg)
    assert _states(events) == [State.STARTING, State.RUNNING]
    assert json.loads((tmp / "cfg" / "sing-box.json").read_text("utf-8")) == cfg
    assert ("log", {"line": "[sing-box] started"}) in events
    assert [c["id"] for c in r.api.connections()["connections"]] == ["c1", "c2"]
    r.api.disconnect("c1")
    assert [c["id"] for c in r.api.connections()["connections"]] == ["c2"]
    r.api.disconnect()
    assert r.api.connections()["connections"] == []

    r.apply(cfg)                                    # тот же конфиг — без перезапуска
    assert _states(events) == [State.STARTING, State.RUNNING]
    r.apply(None)
    assert _states(events)[-1] == State.STOPPED and r.api is None


def test_invalid_config_not_started(router):
    r, events, _ = router
    r.apply(_config(final="bad"))
    assert _states(events) == [State.STARTING, State.FAILED]
    assert "bad final" in next(d["detail"] for k, d in events if k == "state" and d["state"] == State.FAILED)
    assert r.api is None
    time.sleep(2.5)                                 # невалидный конфиг не перезапускается
    assert _states(events)[-1] == State.FAILED


def test_crash_restarts(router):
    r, events, _ = router
    r.apply(_config())
    r._box.stop()                                   # процесс «упал»
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and not (len(s := _states(events)) > 3 and s[-1] == State.RUNNING):
        time.sleep(0.2)
    assert _states(events)[:3] == [State.STARTING, State.RUNNING, State.FAILED]
    assert _states(events)[-1] == State.RUNNING


@pytest.fixture
def remote(router, monkeypatch):
    """RemoteRouter с посредником — дочерний python (в Windows его запускает UAC)."""
    _, _, tmp = router
    helpers = []

    def spawn(args):
        p = Process(Executable(sys.executable, str(Path(__file__).resolve().parents[1])))
        code = ("import sys; from common.runtime import helper; from engine.singbox import remote; "
                "remote.main(helper.parse(sys.argv))")
        p.start(["-c", code, *args.argv()])
        helpers.append(p)
        return True
    monkeypatch.setattr(helper, "spawn", spawn)
    events = []
    r = RemoteRouter(str(tmp / "sing-box"), tmp / "cfg" / "sing-box.json",
                     lambda kind, data: events.append((kind, data)))
    yield r, events, helpers
    r.close()
    for p in helpers:
        p.stop()


def _wait(events, state, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and _states(events)[-1:] != [state]:
        time.sleep(0.1)
    return _states(events)[-1:] == [state]


def test_remote_router(remote):
    r, events, helpers = remote
    r.apply(_config())
    assert _wait(events, State.RUNNING) and r.api.ready()
    assert ("log", {"line": "[sing-box] started"}) in events
    r.stop()                                         # sing-box остановлен, посредник остаётся
    assert _wait(events, State.STOPPED) and r.api is None and helpers[0].alive
    r.apply(_config())
    assert _wait(events, State.RUNNING) and len(helpers) == 1
    r.close()                                        # приложение завершается — посредник тоже
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and helpers[0].alive:
        time.sleep(0.1)
    assert not helpers[0].alive


def test_remote_guard(remote):
    """Сторожа обновления запускает посредник; ошибка запуска (здесь — нет Program Files) доходит до программы."""
    r, events, _ = remote
    with pytest.raises(OSError, match=re.escape(T.singbox.helper_exited)):
        guard.prepare(r.start_guard, [])                    # посредника нет
    r.apply(_config())
    assert _wait(events, State.RUNNING)
    with pytest.raises(OSError, match="Program Files"):
        guard.prepare(r.start_guard, ["xray"])
    assert r.api                                      # sing-box продолжает работать


def test_remote_rejects_non_object(remote):
    r, events, _ = remote
    r.apply([])
    assert _wait(events, State.FAILED)
    assert "не объект JSON" in next(d["detail"] for k, d in events if k == "state" and d["state"] == State.FAILED)


def test_remote_declined(router, monkeypatch):
    _, _, tmp = router
    events, calls = [], []
    monkeypatch.setattr(helper, "spawn", lambda args: calls.append(args) or False)
    r = RemoteRouter("sing-box", tmp / "sb.json", lambda kind, data: events.append((kind, data)))
    r.apply(_config())
    r.apply(_config())                               # после отказа UAC больше не спрашивается
    assert len(calls) == 1 and _states(events)[-1] == State.FAILED
    r.declined = False
    r.apply(_config())
    assert len(calls) == 2


def test_tun_declined_turns_routing_off(tmp_path, monkeypatch):
    """Отказ UAC: маршрутизация выключается (on_declined), причина остаётся в status и после остановки."""
    monkeypatch.setattr(helper, "spawn", lambda args: False)
    monkeypatch.setattr(tun.winapi, "is_admin", lambda: False)
    events, off = [], []
    t = tun.Tun(Settings(), tmp_path / "sb.json", lambda *e: events.append(e), lambda: off.append(1))
    try:
        t._apply(_config(), None, "", set(), False)
        t._apply(_config(), None, "", set(), False)   # уже стоявшая в очереди: UAC не спрашивается
        t._apply(None, None, "", set(), False)          # маршрутизация выключена
        assert off == [1] and t.status == Status(State.FAILED, T.singbox.uac_denied)
    finally:
        t.close()


def test_api_port_busy(router):
    """Порт Clash API занят (второй sing-box): FAILED до запуска, а не ответ чужого API."""
    r, events, _ = router
    cfg = _config()
    port = int(cfg["experimental"]["clash_api"]["external_controller"].rsplit(":", 1)[1])
    with socket.create_server(("127.0.0.1", port)):
        r.apply(cfg)
    assert _states(events) == [State.STARTING, State.FAILED] and r.api is None
    assert str(port) in next(d["detail"] for k, d in events if k == "state" and d["state"] == State.FAILED)


def test_output_without_uptime(router):
    r, events, _ = router
    r._on_output("INFO[0005] [1672 0ms] inbound/tun[tun-in]: inbound connection to 198.18.0.13:443")
    assert ("log", {"line": "[sing-box] INFO [1672 0ms] inbound/tun[tun-in]: inbound connection to 198.18.0.13:443"}) \
        in events
