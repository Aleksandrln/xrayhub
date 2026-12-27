"""app/services/conns.py: опрос соединений роутера."""
from app.services import conns
from app.services.conns import Conn, Connections, _Totals, _Traffic
from common.threads import ThreadPool
from engine.singbox.program import RouterError


def test_traffic_speed():
    assert _Totals(12.0, 3000, 500).speed(_Totals(10.0, 1000, 700)) == _Traffic(1000.0, 0.0)   # счётчик сброшен


def test_connections(inline_pool, monkeypatch):
    """Опрос роутера: поля ответа, скорость по приросту, строка запуска — раз на процесс и только для страницы
    «Соединения». Роутер не ответил — пусто, его остановили — тоже."""
    clock, read, events = [10.0], [], []
    monkeypatch.setattr(conns.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(conns.processes, "command_line", lambda pid: read.append(pid) or f"cmd{pid}")
    answer = {"n": 1, "event": "conns", "up": 100, "down": 200, "conns": [
        {"id": 1, "action": "group", "group": "g", "rule": "r", "reason": "child", "by": "/a", "pid": 7, "port": 443,
         "network": "tcp", "source": "1.1.1.1:5", "host": "x.com", "chain": ["/c", "/a"], "started": 5, "up": 10,
         "down": 20, "later": "незнакомое поле"},
        {"id": 2, "action": "direct", "reason": "protect", "port": 1, "started": 5}]}
    asked = []
    c = Connections(lambda command: asked.append(command) or answer, lambda *e: events.append(e))
    c.poll(True)
    assert c.items == [Conn(1, "group", "g", "r", "child", "/a", "tcp", "1.1.1.1:5", "x.com", "", 443, 7, ("/c", "/a"),
                            5, 10, 20), Conn(2, "direct", reason="protect", port=1, started=5)]
    assert c.cmdlines == {} and not read and c.speeds == {}
    clock[0] = 12.0
    answer |= {"up": 300, "down": 200}
    answer["conns"] = [answer["conns"][0] | {"up": 30}, {"id": 3, "action": "block", "pid": 7}]
    c.poll(True, True)
    assert c.traffic == _Traffic(100.0, 0.0) and c.speeds == {1: _Traffic(10.0, 0.0)} and c.cmdlines == {7: "cmd7"}
    c.poll(True)
    assert c.cmdlines == {7: "cmd7"} and read == [7]
    c.disconnect([1, 3])
    c.disconnect()
    assert [a for a in asked if a["cmd"] == "close"] == [{"cmd": "close", "ids": [1, 3]}, {"cmd": "close", "all": True}]

    def broken(command: dict) -> dict:
        raise RouterError("нет связи")
    c._ask = broken
    c.disconnect([1])
    assert c.items == [] and c.speeds == {} and [k for k, *_ in events[-3:]] == ["error", "log", "conns"]
    c.poll(False)
    assert c.cmdlines == {} and c.traffic == _Traffic()
    c.close()


def test_conn_poll_not_queued_twice(monkeypatch):
    """Пока опрос в очереди или идёт, новый не ставится; после него — снова."""
    queued = []
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: queued.append((fn, args)))
    c = Connections(lambda command: {}, lambda *a: None)
    c.poll(True)
    c.poll(True)
    assert len(queued) == 1
    fn, args = queued.pop()
    fn(*args)
    c.poll(True)
    assert len(queued) == 1
