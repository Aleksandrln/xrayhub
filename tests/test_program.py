"""Program и Process на дочернем python вместо xray."""
import sys
import threading

import pytest

from common import loopback, winapi
from common.runtime.models import Executable
from common.runtime.program import Program

_PY = Executable(sys.executable)

_ECHO = "import sys\nfor line in sys.stdin: print(line.upper(), end='', flush=True)"
_SLEEP = "import time; print('up', flush=True); time.sleep(60)"


def test_stdin_output_and_exit():
    lines = []
    p = Program(_PY, on_line=lines.append)
    p.spawn(["-c", _ECHO + "\nsys.exit(3)"], b"a\n\nb\n")
    assert not p.wait_until(lambda: False, 10)
    assert p.last_lines(5) == "A\nB"
    assert lines == ["A", "B"]
    assert not p.alive and p.returncode == 3


def test_stop_and_respawn_keeps_single_instance():
    with Program(_PY) as p:
        p.spawn(["-c", _SLEEP])
        assert p.wait_until(lambda: p.last_lines(1) == "up", 10)
        p.spawn(["-c", _ECHO], b"x\n")
        assert not p.wait_until(lambda: False, 10)
        assert p.last_lines(5) == "X"
        p.spawn(["-c", _SLEEP])
    assert not p.alive


def test_failing_callback_does_not_stop_reader():
    seen = threading.Event()

    def cb(line):
        seen.set()
        raise ValueError(line)

    p = Program(_PY, on_line=cb)
    p.spawn(["-c", "print('1'); print('2')"])
    assert not p.wait_until(lambda: False, 10)
    assert seen.is_set() and p.last_lines(5) == "1\n2"


def test_call_and_spawn_errors():
    p = Program(_PY)
    r = p.call(["-c", "import sys; print(sys.stdin.read()); sys.exit('err')"], b"in")
    assert (r.code, r.out.strip(), r.err.strip()) == (1, "in", "err")
    with pytest.raises(TimeoutError):
        p.call(["-c", "import time; time.sleep(5)"], timeout=0.3)
    with pytest.raises(OSError):
        Program(Executable("/nonexistent/xray")).spawn([])


def test_listeners_own_socket():
    """Слушающий порт этого процесса виден с именем exe."""
    with loopback.listen() as s:
        assert winapi.listeners().get(s.getsockname()[1])
