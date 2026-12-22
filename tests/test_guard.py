"""Обновление с блокировкой сети: структуры и фильтры WFP, сторож (без WFP), консоль обновления с имитацией msiexec
и программы. Сами фильтры — scripts/check_update_guard.py (Windows)."""
import ctypes
import dataclasses
import json
import queue
import sys
import threading
import time
from pathlib import Path

import pytest

from app.services import tun
from app.state.models import Settings
from common import loopback, wfp
from common.runtime import guard, updater
from common.texts import T
from engine.status import State, Status

_ROOT = Path(__file__).resolve().parents[1]
# Новая версия: подключается к консоли, как run.pyw (updater.Report), и сообщает состояния из файла states.
_APP = '''#!{python}
import sys, time
sys.path.insert(0, {root!r})
from common.runtime import updater
report = updater.Report.from_argv(sys.argv)
for line in open(__file__ + ".states").read().split("|"):
    if line == "wait":
        time.sleep(60)
    elif line:
        report.send(line == "running", "" if line == "running" else line)
        time.sleep(0.5)
'''


def test_layout():
    """Размеры структур fwpmtypes.h (x64)."""
    sizes = {wfp._Session: 72, wfp._SubLayer: 72, wfp._Filter: 200, wfp._Condition: 40, wfp._Value: 16, wfp._V6Mask: 17}
    assert {s: ctypes.sizeof(s) for s in sizes} == sizes
    assert (wfp._Filter.weight.offset, wfp._Filter.action.offset, wfp._Filter.id.offset) == (96, 128, 176)


def test_rules():
    """Запрет — на всех слоях без условий и легче разрешений; программе — только UDP по IPv6."""
    rules = list(wfp._wfp_rules(["xray", "sing-box"], "app", 3390))
    block = [r for r in rules if r.action == wfp._BLOCK]
    assert len(block) == 1 and set(block[0].layers) == {*wfp._V4, *wfp._V6} and not block[0].conditions
    assert all(r.conditions for r in rules if r.action == wfp._PERMIT)
    app = [r for r in rules if any(v == "app" for _, _, v in r.conditions)]
    assert [r.layers for r in app] == [(wfp._OUT6,)] and (wfp._PROTOCOL, wfp._UINT8, 17) in app[0].conditions
    rdp = [r for r in rules if (wfp._LOCAL_PORT, wfp._UINT16, 3390) in r.conditions]
    assert len(rdp) == 1 and set(rdp[0].layers) == {*wfp._V4, *wfp._V6} and len(rdp[0].conditions) == 1
    assert len(list(wfp._wfp_rules(["xray", "sing-box"], "app", 0))) == len(rules) - 1
    keep = []
    sub = wfp._guid(wfp._FLAGS)
    weights = {r.action: wfp._wfp_filter(r, r.layers[0], sub, keep).weight.value for r in rules
               if not any(k == wfp._BLOB for _, k, _ in r.conditions)}
    assert weights[wfp._PERMIT] > weights[wfp._BLOCK]


@pytest.fixture
def guarded(monkeypatch):
    """Сторож в потоке вместо процесса; released — блокировка снята."""
    released, seen = threading.Event(), []
    monkeypatch.setattr(guard.wfp, "block", lambda cores, app: seen.append((cores, app)) or 7)
    monkeypatch.setattr(guard.wfp, "release", lambda h: released.set())

    def launch(args):
        assert guard.parse(["x", "--update-guard", json.dumps(dataclasses.asdict(args))]) == args
        threading.Thread(target=guard.main, args=(args,), daemon=True).start()

    return launch, released, seen


def test_guard_holds_until_console_closes(guarded):
    launch, released, seen = guarded
    g = guard.prepare(launch, ["xray", "sing-box"])
    assert seen == [(["xray", "sing-box"], sys.executable)] and g.exe == sys.executable
    loopback.connect(g.port, 1).close()                       # чужое подключение блокировку не снимает
    link = loopback.JsonLines(loopback.connect(g.port, 1))
    link.send({"token": g.token})
    assert not released.wait(0.3)
    link.close()
    assert released.wait(5)


def test_guard_without_console(guarded, monkeypatch):
    """Консоль не подключилась — блокировка снимается сама."""
    monkeypatch.setattr(guard, "_CONSOLE_TIMEOUT", 0.2)
    launch, released, _ = guarded
    guard.prepare(launch, [])
    assert released.wait(5)


def test_guard_failed(guarded, monkeypatch):
    launch, _, _ = guarded

    def fail(*args):
        raise OSError("0x80320009")

    monkeypatch.setattr(guard.wfp, "block", fail)
    with pytest.raises(OSError, match="0x80320009"):
        guard.prepare(launch, [])
    monkeypatch.setattr(guard, "_copy", fail)                  # копия не создана: ошибка — от start
    with pytest.raises(OSError, match="0x80320009"):
        guard.prepare(guard.start, [])


def test_tun_block_network(tmp_path):
    """sing-box не работает — сеть не блокируется; каждое состояние — в on_status."""
    t = tun.Tun(Settings(), tmp_path / "sb.json", lambda *e: None, lambda: None)
    seen = []
    t.on_status = seen.append
    try:
        assert t.block_network([]) is None
        t._on_router("state", {"state": State.RUNNING, "detail": ""})
        assert seen == [Status(State.RUNNING)]
    finally:
        t.close()


class _Console:
    def __init__(self):
        self.text, self.keys = [], queue.Queue()

    def say(self, text):
        self.text.append(text)

    def key(self):
        return "" if self.keys.empty() else self.keys.get()


@pytest.fixture
def update(tmp_path, monkeypatch):
    """start(коды msiexec, состояния новой версии, клавиши) → (консоль, число установок) после конца обновления."""
    if sys.platform == "win32":
        pytest.skip("имитация — скрипт с shebang")
    exe = tmp_path / "app"
    exe.write_text(_APP.format(python=sys.executable, root=str(_ROOT)))
    exe.chmod(0o755)
    apps = []

    def start(codes, states, keys=""):
        (tmp_path / "app.states").write_text(states)
        left, console = list(codes), _Console()
        for k in keys:
            console.keys.put(k)
        monkeypatch.setattr(updater.winapi, "install_msi", lambda msi, log: left.pop(0))
        u = updater._Update(updater.Args(str(tmp_path / "x.msi"), str(exe), 0, "", "ru"), console)
        apps.append(u)
        u.run()
        return console, len(codes) - len(left)

    yield start
    for u in apps:
        u._close_app()


@pytest.mark.parametrize("code", [0, 3010])
def test_update_ok(update, code):
    console, _ = update([code], "running|wait")
    assert console.text[-1] == T.updater.done and len(console.text) == 4


def test_update_install_failed(update):
    """MSI не установился: повтор, затем прежняя версия."""
    console, installs = update([1603, 1618], "running|wait", "21")
    menus = [t for t in console.text if T.updater.still_blocked in t]
    assert installs == 2 and len(menus) == 2 and "1603" in menus[0] and "1618" in menus[1]
    assert console.text[-1] == T.updater.done


@pytest.mark.parametrize("states, problem", [("", T.updater.app_exited), ("отказ UAC|wait", "отказ UAC")])
def test_update_tun_failed(update, states, problem):
    """TUN не поднялся — меню; 3 — разблокировать."""
    console, _ = update([0], states, "x93")
    assert problem in console.text[-1] and T.updater.unblock in console.text[-1]


def test_update_recovers_in_menu(update):
    """TUN поднялся, пока меню открыто, — конец без ответа."""
    console, _ = update([0], "сбой|running|wait")
    assert "сбой" in console.text[-2] and console.text[-1] == T.updater.done


def test_update_slow(update, monkeypatch):
    monkeypatch.setattr(updater, "_TUN_TIMEOUT", 0.3)
    started = time.monotonic()
    console, _ = update([0], "wait", "3")
    assert T.updater.tun_slow in console.text[-1] and time.monotonic() - started < 10


def test_report_without_console():
    """Консоль уже закрыта — программа запускается как обычно."""
    assert updater.Report.from_argv(["x"]) is None
    assert updater.Report.from_argv(["x", "--updated", '{"port": 1, "token": "t"}']) is None
    assert updater.Report.from_argv(["x", "--updated", "{"]) is None
