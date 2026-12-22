"""Проверка на Windows: блокировка сети на время обновления (common/wfp.py) и сторож (common/runtime/guard.py).

Сеть компьютера блокируется на несколько секунд. «Ядро», которому сеть разрешена, — копия curl.exe во временном
каталоге. Права администратора скрипт запросит сам. Результат — в окне и в check_update_guard.txt рядом со скриптом.
    python scripts\\check_update_guard.py
"""
import ctypes
import http.server
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

URL = "http://1.1.1.1/"
CURL = r"C:\Windows\System32\curl.exe"
RESULT = HERE / "check_update_guard.txt"
RDP_PORT = 45389   # вместо настоящего: его держит служба удалённого рабочего стола
_failed = []


def out(text: str) -> None:
    print(text, flush=True)
    with RESULT.open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def check(name: str, ok: bool) -> None:
    out(("OK   " if ok else "НЕТ  ") + name)
    if not ok:
        _failed.append(name)


def reaches(exe: str, url: str = URL, *args: str) -> bool:
    command = [exe, *args, "-s", "-o", "NUL", "--noproxy", "*", "-m", "4", url]
    return subprocess.run(command, check=False).returncode == 0


def udp6() -> str:
    """Проверка маршрута IPv6, как в services/tun._ipv6_mode: '' — прошла, иначе ошибка."""
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:
            s.connect(("2001:4860:4860::8888", 53))
        return ""
    except OSError as e:
        return str(e.winerror)


def held(core: str) -> None:
    """Проверки при включённой блокировке."""
    check("чужая программа: соединение запрещено", not reaches(CURL))
    check("ядро: соединение разрешено", reaches(core))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    check("localhost: доступен", reaches(CURL, f"http://127.0.0.1:{server.server_address[1]}/"))
    server.shutdown()
    check("порт RDP: соединение разрешено", reaches(CURL, URL, "--local-port", str(RDP_PORT)))


def run() -> None:
    from common import loopback, wfp, winapi
    from common.runtime import guard
    check(f"порт RDP из реестра: {winapi.rdp_port()}", winapi.rdp_port() > 0)
    winapi.rdp_port = lambda: RDP_PORT
    with tempfile.TemporaryDirectory() as tmp:
        core = str(shutil.copy(CURL, Path(tmp) / "core.exe"))
        check("до блокировки сеть есть", reaches(CURL) and reaches(core))
        before = udp6()

        handle = wfp.block([core], sys.executable)
        try:
            held(core)
            check(f"XrayHub: проверка маршрута IPv6 не изменилась ({before or 'маршрут есть'})", udp6() == before)
            Path(core).unlink()                         # установщик заменяет файл — разрешение остаётся
            shutil.copy(CURL, core)
            check("ядро: разрешено и после замены файла", reaches(core))
        finally:
            wfp.release(handle)
        check("после снятия сеть есть", reaches(CURL))

        # Сторож — отдельный процесс из исходников, без копии в Program Files.
        procs: list[subprocess.Popen] = []

        def launch(args: guard.Args) -> None:
            code = (f"import sys; sys.path.insert(0, {str(HERE.parent)!r}); from common.runtime import guard; "
                    f"guard.main(guard.{args!r})")
            procs.append(subprocess.Popen([sys.executable, "-c", code]))

        g = guard.prepare(launch, [core])
        link = loopback.JsonLines(loopback.connect(g.port, 5))
        link.send({"token": g.token})
        check("сторож: сеть заблокирована", not reaches(CURL))
        link.close()
        procs[0].wait(10)
        check("сторож: консоль закрыта — сеть есть", reaches(CURL))

        guard.prepare(launch, [core])
        check("сторож: снова заблокирована", not reaches(CURL))
        procs[1].kill()
        procs[1].wait(10)
        time.sleep(0.5)
        check("сторож убит — сеть есть", reaches(CURL))


def main() -> int:
    if not ctypes.windll.shell32.IsUserAnAdmin():
        ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f'"{Path(__file__).resolve()}" --pause',
                                            None, 1)
        return 0
    RESULT.unlink(missing_ok=True)
    try:
        run()
    except Exception:  # noqa: BLE001 — окно закроется, ошибка нужна в файле
        out(traceback.format_exc())
        _failed.append("ошибка")
    out(f"Не прошло: {len(_failed)}" if _failed else "Всё прошло")
    if "--pause" in sys.argv:
        input("Enter — закрыть ")
    return bool(_failed)


if __name__ == "__main__":
    sys.exit(main())
