"""Router, SingBox и RemoteRouter (посредник) на имитации sb-router (скрипт python): запуск, правила, команды,
остановка."""
import json
import re
import sys
import threading
import time
from pathlib import Path

import pytest

from app.services import tun
from common.runtime import guard, helper
from common.runtime.models import Executable
from common.runtime.process import Process
from common.texts import T
from engine.singbox import config as singbox_config
from engine.singbox.program import RouterError
from engine.singbox.remote import RemoteRouter
from engine.singbox.router import Router
from engine.status import State, Status

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="имитация — скрипт с shebang")

# Правила имитации: "fail" — не запуститься, "reject" — отклонить, "hang" — не отвечать.
_FAKE = '''#!{python}
import json, sys
args = sys.argv[1:]
def say(**msg):
    print(json.dumps(msg), flush=True)
print("INFO[0000] started", file=sys.stderr, flush=True)
if json.load(open(args[args.index("-c") + 1]))["log"] == {{"level": "debug"}}:
    say(event="failed", error="bad config")
    sys.exit(1)
state = None
for line in sys.stdin:
    c = json.loads(line)
    n = c["n"]
    if c["cmd"] == "apply":
        new = c["state"]
        if "hang" in new:
            continue
        if "reject" in new:
            say(n=n, event="applied", error="bad rule")
            continue
        say(n=n, event="applied")
        if state is None and "fail" in new:
            say(event="failed", error="no tun")
            sys.exit(1)
        if state is None:
            say(event="warning", error="no etw")
            say(event="ready")
        state = new
    elif c["cmd"] == "conns":
        say(n=n, event="conns", state=state)
    elif c["cmd"] == "crash":
        print("panic: x", file=sys.stderr, flush=True)
        sys.exit(2)
print("bye", file=sys.stderr, flush=True)
'''


@pytest.fixture
def router(tmp_path):
    exe = tmp_path / "sb-router"
    exe.write_text(_FAKE.format(python=sys.executable))
    exe.chmod(0o755)
    events = []
    r = Router(str(exe), tmp_path / "cfg" / "config.json", lambda kind, data: events.append((kind, data)))
    yield r, events, tmp_path
    r.stop()


_CONFIG = singbox_config.config()


def _states(events):
    return [d["state"] for k, d in events if k == "state"]


def _detail(events):
    return next(d["detail"] for k, d in reversed(events) if k == "state")


def _log(events):
    return [d["line"] for k, d in events if k == "log"]


def _rules(r):
    """Правила, которые держит процесс."""
    return r.ask({"cmd": "conns"})["state"]


def test_start_rules_and_stop(router):
    r, events, tmp = router
    r.apply(_CONFIG, {"v": 1})
    assert _states(events) == [State.STARTING, State.RUNNING] and r.running and _rules(r) == {"v": 1}
    assert json.loads((tmp / "cfg" / "config.json").read_text("utf-8")) == _CONFIG
    r.apply(_CONFIG, {"v": 2})                      # тот же конфиг — правила без перезапуска
    assert _states(events) == [State.STARTING, State.RUNNING] and _rules(r) == {"v": 2}
    r.apply(_CONFIG, {"reject": 1})                 # не приняты — действуют прежние
    assert ("rejected", {"error": "bad rule"}) in events and _rules(r) == {"v": 2}
    r.apply(singbox_config.config("error"), {"v": 3})
    assert _states(events)[2:] == [State.STARTING, State.RUNNING] and _rules(r) == {"v": 3}
    r.apply(None)
    assert _states(events)[-1] == State.STOPPED and not r.running
    assert "[sing-box] INFO started" in _log(events) and "[sing-box] WARN no etw" in _log(events)
    assert _log(events)[-1] == "[sing-box] bye"     # канал закрыт — процесс завершился сам, TUN убран
    with pytest.raises(RouterError):
        r.ask({"cmd": "conns"})


@pytest.mark.parametrize("config, state, error", [
    (singbox_config.config("debug"), {}, "bad config"), (_CONFIG, {"fail": 1}, "no tun"),
    (_CONFIG, {"reject": 1}, "bad rule")])
def test_not_started(router, config, state, error):
    """Причина — из ответа роутера, сразу: тайм-аут запуска не ждём."""
    r, events, _ = router
    begin = time.monotonic()
    r.apply(config, state)
    assert _states(events) == [State.STARTING, State.FAILED] and error in _detail(events) and not r.running
    assert time.monotonic() - begin < 5


def test_missing_exe(tmp_path):
    events = []
    r = Router(str(tmp_path / "nope"), tmp_path / "c.json", lambda kind, data: events.append((kind, data)))
    r.apply(_CONFIG, {})
    r.stop()
    assert _states(events) == [State.STARTING, State.FAILED, State.STOPPED]


def test_crash_restarts_with_last_rules(router):
    r, events, _ = router
    r.apply(_CONFIG, {"v": 1})
    r.apply(_CONFIG, {"v": 2})
    with pytest.raises(RouterError, match="panic: x"):
        r.ask({"cmd": "crash"})
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and not (len(s := _states(events)) > 3 and s[-1] == State.RUNNING):
        time.sleep(0.1)
    assert _states(events) == [State.STARTING, State.RUNNING, State.FAILED, State.STARTING, State.RUNNING]
    assert "panic: x" in next(d["detail"] for k, d in events if k == "state" and d["state"] == State.FAILED)
    assert _rules(r) == {"v": 2}


def test_retry_pauses(router):
    """Три попытки через 1 с, затем паузы растут до 30 с. Правка правил — попытка сразу, очередная
    отсчитывается от неё."""
    r, events, _ = router
    with r._lock:   # сторож не вмешивается
        r.apply(_CONFIG, {"fail": 1})
        assert events[-2] == ("state", {"state": State.FAILED, "detail": _detail(events), "retry": 1})
        assert [r._backoff.failed() for _ in range(3)] == [1, 5, 10]
        r._backoff._retry_at = 0                    # очередная попытка — вот-вот
        r.apply(_CONFIG, {"fail": 2})
        assert _states(events) == [State.STARTING, State.FAILED] * 2 and 15 < r._backoff.left <= 20
        assert [r._backoff.failed() for _ in range(2)] == [30, 30]
        r.apply(_CONFIG, {"v": 3})
    assert _states(events)[-1] == State.RUNNING and _rules(r) == {"v": 3}
    r.apply(None)
    r.apply(_CONFIG, {"fail": 1})                   # выключили и включили — паузы с первой
    assert r._backoff.left <= 1


def test_no_answer(router):
    """Ответа нет — RouterError по тайм-ауту, следующие команды получают свои ответы."""
    r, _, _ = router
    r.apply(_CONFIG, {"v": 1})
    with pytest.raises(RouterError, match="0.2"):
        r._box.apply({"hang": 1}, timeout=0.2)
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(_rules(r))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert answers == [{"v": 1}] * 8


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
    r = RemoteRouter(str(tmp / "sb-router"), tmp / "cfg" / "config.json",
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
    r.apply(_CONFIG, {"v": 1})
    assert _wait(events, State.RUNNING) and _rules(r) == {"v": 1}
    assert "[sing-box] INFO started" in _log(events)
    r.apply(_CONFIG, {"v": 2})
    assert _rules(r) == {"v": 2} and _states(events).count(State.RUNNING) == 1
    r.apply(_CONFIG, {"reject": 1})
    assert _rules(r) == {"v": 2} and ("rejected", {"error": "bad rule"}) in events
    with pytest.raises(RouterError, match="panic: x"):   # ошибка команды доходит до приложения
        r.ask({"cmd": "crash"})
    r.stop()                                         # роутер остановлен, посредник остаётся
    assert _wait(events, State.STOPPED) and not r.running and helpers[0].alive
    r.apply(_CONFIG, {"v": 1})
    assert _wait(events, State.RUNNING) and len(helpers) == 1
    r.close()                                        # приложение завершается — посредник тоже
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and helpers[0].alive:
        time.sleep(0.1)
    assert not helpers[0].alive
    with pytest.raises(RouterError):
        r.ask({"cmd": "conns"})


def test_remote_retry(remote):
    """Пауза до повтора доходит из посредника."""
    r, events, _ = remote
    r.apply(_CONFIG, {"fail": 1})
    assert _wait(events, State.FAILED)
    assert next(d["retry"] for k, d in events if k == "state" and d["state"] == State.FAILED) == 1


def test_remote_helper_lost(remote):
    """Посредник пропал — команды не ждут тайм-аута, состояние FAILED."""
    r, events, helpers = remote
    r.apply(_CONFIG, {"v": 1})
    assert _wait(events, State.RUNNING)
    helpers[0].stop()
    assert _wait(events, State.FAILED)
    with pytest.raises(RouterError):
        r.ask({"cmd": "conns"})


def test_remote_crash_logged(remote):
    """Посредник упал сам — стек в логе приложения."""
    r, events, _ = remote
    r.apply(_CONFIG, {"v": 1})
    assert _wait(events, State.RUNNING)
    r._link.send({"apply": None})                    # нет "lang" — KeyError
    assert _wait(events, State.FAILED) and _detail(events) == T.singbox.helper_exited
    crash = next(line for line in _log(events) if "KeyError: 'lang'" in line)
    assert crash.startswith("[сбой] процесс с правами администратора: ") and "in main" in crash
    assert _log(events)[-1] == "[sing-box] bye"      # роутер остановлен обычным образом


def test_remote_guard(remote):
    """Сторожа обновления запускает посредник; ошибка запуска (здесь — нет Program Files) доходит до программы."""
    r, events, _ = remote
    with pytest.raises(OSError, match=re.escape(T.singbox.helper_exited)):
        guard.prepare(r.start_guard, [])                    # посредника нет
    r.apply(_CONFIG, {"v": 1})
    assert _wait(events, State.RUNNING)
    with pytest.raises(OSError, match="Program Files"):
        guard.prepare(r.start_guard, ["xray"])
    assert _rules(r) == {"v": 1}                      # роутер продолжает работать


def test_remote_declined(router, monkeypatch):
    _, _, tmp = router
    events, calls = [], []
    monkeypatch.setattr(helper, "spawn", lambda args: calls.append(args) or False)
    r = RemoteRouter("router", tmp / "sb.json", lambda kind, data: events.append((kind, data)))
    r.apply(_CONFIG, {})
    r.apply(_CONFIG, {})                               # после отказа UAC больше не спрашивается
    assert len(calls) == 1 and _states(events)[-1] == State.FAILED
    r.declined = False
    r.apply(_CONFIG, {})
    assert len(calls) == 2


def test_tun_failed_toast(tmp_path):
    """Тост о сбое — один на серию попыток; снова — после работы sing-box и после включения маршрутизации."""
    events = []
    t = tun.Tun("router", tmp_path / "sb.json", lambda *e: events.append(e), lambda: None)

    def toasts(*states):
        events.clear()
        for state in states:
            t._on_router("state", {"state": state, "detail": "не вышло:\nлог\nпричина"
                                   if state == State.FAILED else ""})
        return [args[0] for kind, *args in events if kind == "error"]
    try:
        text = T.tun.failed_toast.format(error="не вышло:\nпричина")
        assert toasts(*(State.STARTING, State.FAILED) * 4) == [text]
        assert toasts(State.STARTING, State.RUNNING, State.FAILED) == [text]
        t.rearm()
        assert toasts(State.FAILED) == [text]
    finally:
        t.close()


def test_tun_declined_turns_routing_off(tmp_path, monkeypatch):
    """Отказ UAC: маршрутизация выключается (on_declined), причина остаётся в status и после остановки."""
    monkeypatch.setattr(helper, "spawn", lambda args: False)
    monkeypatch.setattr(tun.winapi, "is_admin", lambda: False)
    events, off = [], []
    t = tun.Tun("router", tmp_path / "sb.json", lambda *e: events.append(e), lambda: off.append(1))
    try:
        t._apply(_CONFIG, {}, "")
        t._apply(_CONFIG, {}, "")   # уже стоявшая в очереди: UAC не спрашивается
        t._apply(None, None, "")        # маршрутизация выключена
        assert off == [1] and t.status == Status(State.FAILED, T.singbox.uac_denied)
    finally:
        t.close()
