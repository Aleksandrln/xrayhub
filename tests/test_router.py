"""Router и SingBox на имитации sing-box (скрипт python): проверка конфига, запуск, Clash API, остановка."""
import json
import sys
import time

import pytest

from common.runtime.xray import free_port
from engine import singconf
from engine.core import State
from engine.router import Router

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


def _config(final=singconf.DIRECT):
    c = singconf.config([singconf.Route(10808, ["a.exe"])], singconf.DIRECT, ["xray"], free_port(), "secret")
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
    r.api.close("c1")
    assert [c["id"] for c in r.api.connections()["connections"]] == ["c2"]
    r.api.close()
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
