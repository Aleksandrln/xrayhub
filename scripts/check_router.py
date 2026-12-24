"""Проверка xrayhub-router на Windows (docs/router.md): потомки и папки, первые соединения после запуска, смена правил,
UDP после блокировки, FakeIP, хаб xray, ping, скорость. XrayHub эту программу пока не использует.

Часть 1 — в TUN только 1.1.1.1 и 162.159.200.123 (NTP). Часть 2 — весь трафик компьютера около минуты идёт через TUN
напрямую, страница или звонок могут прерваться; без неё — --part1. Маршрутизацию в XrayHub и другие VPN выключить.
Права администратора скрипт запросит сам. Результат — в окне и в check_router.txt рядом со скриптом.
    python scripts\\check_router.py [--router C:\\путь\\xrayhub-router.exe] [--xray C:\\путь\\xray.exe] [--part1]
xrayhub-router.exe без пути ищется рядом со скриптом и в router\\build\\, xray.exe — как в XrayHub.
"""
import argparse
import contextlib
import ctypes
import json
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

TCP_TARGET, UDP_TARGET = "1.1.1.1", "162.159.200.123"
DOMAIN = "example.com"
SPEED_URL = "https://speed.cloudflare.com/__down?bytes=50000000"
CURL = shutil.which("curl.exe") or r"C:\Windows\System32\curl.exe"
CMD = r"C:\Windows\System32\cmd.exe"
RESULT = HERE / "check_router.txt"
SECRET = "check-hub-secret"
DIRECT, BLOCK = {"action": "direct"}, {"action": "block"}
failed: list[str] = []


def out(text: str = "") -> None:
    print(text, flush=True)
    with RESULT.open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def check(ok: bool, text: str) -> None:
    out(f"   {'OK  ' if ok else 'НЕТ '}{text}")
    if not ok:
        failed.append(text)


def group(name: str) -> dict:
    return {"action": "group", "group": name}


def elevate() -> None:
    command = subprocess.list2cmdline([sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]])
    out("Нет прав администратора — открываю окно с правами (подтвердите запрос UAC). Результат будет там.")
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f'/k "{command}"', str(HERE), 1) <= 32:
        out("Права администратора не получены — TUN без них не запустить.")


class Router:
    """Процесс xrayhub-router: команда — ответ (docs/router.md, «Команды»)."""

    def __init__(self, exe: str, config: dict, work: Path, hub_port: int, protect: list[str]) -> None:
        from common import loopback
        path = work / "router.json"
        path.write_text(json.dumps(config, indent=1), "utf-8")
        self._state = {"hub_port": hub_port, "protect": protect,
                       "groups": {g: loopback.user_id(SECRET, f"port-{g}") for g in ("g1", "g2")}}
        self.warnings: list[str] = []
        self._events: queue.Queue = queue.Queue()
        with (work / "router.log").open("a", encoding="utf-8") as log:
            self.proc = subprocess.Popen([exe, "run", "-c", str(path), "-D", str(work)], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8")
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            event = json.loads(line)
            if event["event"] == "warning":
                self.warnings.append(event["error"])
            else:
                self._events.put(event)
        self._events.put({"event": "failed", "error": "процесс завершился, см. router.log"})

    def wait(self, kind: str, timeout: float = 30) -> dict:
        event = self._events.get(timeout=timeout)
        if event["event"] != kind or event.get("error"):
            raise OSError(f"xrayhub-router: ждали {kind}, пришло {event}")
        return event

    def ask(self, kind: str, **command) -> dict:
        self.proc.stdin.write(json.dumps(command) + "\n")
        self.proc.stdin.flush()
        return self.wait(kind)

    def apply(self, rules: list[dict], others: dict) -> float:
        """Момент отправки (perf_counter)."""
        t = time.perf_counter()
        self.ask("applied", cmd="apply", state=self._state | {"rules": rules, "others": others})
        return t

    def close(self) -> tuple[int | None, float]:
        """Закрыть stdin — штатный выход: (код, секунды); None — пришлось завершить."""
        t = time.perf_counter()
        with contextlib.suppress(OSError):
            self.proc.stdin.close()
        try:
            return self.proc.wait(10), time.perf_counter() - t
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return None, time.perf_counter() - t


def http_once() -> str:
    """Одно соединение к TCP_TARGET: ok, reset или текст ошибки."""
    try:
        with socket.create_connection((TCP_TARGET, 80), timeout=3) as s:
            s.sendall(f"HEAD / HTTP/1.1\r\nHost: {TCP_TARGET}\r\nConnection: close\r\n\r\n".encode())
            return "ok" if s.recv(100) else "reset"
    except ConnectionError:
        return "reset"
    except OSError as e:
        return str(e)


class Probe:
    """Новое соединение раз в 50 мс: (момент начала, результат)."""

    def __init__(self) -> None:
        self.results: list[tuple[float, str]] = []
        self.stop = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self.stop:
            t = time.perf_counter()
            self.results.append((t, http_once()))
            time.sleep(0.05)

    def finish(self) -> list[tuple[float, str]]:
        self.stop = True
        self._thread.join(5)
        return self.results


class Udp:
    """Один UDP-сокет шлёт запрос NTP раз в 0,1–0,2 с; answers — моменты ответов (perf_counter)."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.settimeout(0.1)
        self.answers: list[float] = []
        self.stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        query = b"\x1b" + bytes(47)
        while not self.stop:
            with contextlib.suppress(OSError):
                self._sock.sendto(query, (UDP_TARGET, 123))
                self._sock.recvfrom(512)
                self.answers.append(time.perf_counter())
            time.sleep(0.1)

    def since(self, t: float) -> float | None:
        return next((a - t for a in self.answers if a >= t), None)


class Jobs:
    """Программы проверки в каталоге work: xhlaunch.exe — копия cmd.exe (программа правила), xhchild.exe
    и games\\sub\\*.exe — копии curl.exe. Каждое задание пишет ok или no в <имя>.done."""

    def __init__(self, work: Path) -> None:
        self.work = work
        self.launcher, self.folder = work / "xhlaunch.exe", work / "games"
        (self.folder / "sub").mkdir(parents=True)
        shutil.copy(CMD, self.launcher)
        for name in ("xhchild.exe", r"games\sub\xhgame.exe", r"games\sub\xhown.exe"):
            shutil.copy(CURL, work / name)

    def _line(self, name: str, exe: str) -> str:
        return f"{exe} -s -m 6 -o nul http://{TCP_TARGET}/ && echo ok>{name}.done || echo no>{name}.done"

    def _launch(self, args: str) -> None:
        subprocess.Popen(f'"{self.launcher}" /c {args}', cwd=self.work, stdin=subprocess.DEVNULL)

    def child(self, name: str) -> None:
        self._launch(self._line(name, "xhchild.exe"))

    def grandchild(self, name: str) -> None:
        self._launch(f'cmd.exe /c "{self._line(name, "xhchild.exe")}"')

    def left(self, name: str) -> None:
        """Программа правила запустила cmd.exe и сразу завершилась."""
        self._launch(f'start "" /b cmd.exe /c "{self._line(name, "xhchild.exe")}"')

    def orphan(self, name: str) -> None:
        """То же, но соединение — через 2 с после завершения."""
        self._launch(f'start "" /b cmd.exe /c "ping -n 3 127.0.0.1 >nul & {self._line(name, "xhchild.exe")}"')

    def alone(self, name: str, exe: str = "xhchild.exe") -> None:
        """Запуск через WMI: среди предков нет ни программы правила, ни этого скрипта."""
        line = f'cmd.exe /c "{self._line(name, exe)}"'
        script = ("Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
                  f"@{{CommandLine='{line}'; CurrentDirectory='{self.work}'}} | Out-Null")
        subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], check=True, stdout=subprocess.DEVNULL)

    def result(self, name: str, timeout: float = 15) -> str:
        path, end = self.work / f"{name}.done", time.perf_counter() + timeout
        while time.perf_counter() < end:
            if path.is_file() and (text := path.read_text().strip()):
                return text
            time.sleep(0.05)
        return "нет результата"


def closed_after(s: socket.socket, t: float, timeout: float) -> float | None:
    """Через сколько секунд после t соединение закрылось; None — открыто."""
    s.settimeout(timeout)
    try:
        s.recv(1)
    except ConnectionError:
        pass
    except TimeoutError:
        return None
    return time.perf_counter() - t


def curl(url: str, *args: str) -> tuple[int, str]:
    r = subprocess.run([CURL, "-s", "-o", "NUL", "-m", "30", *args, url], capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def ping(host: str) -> bool:
    """Один из трёх ping получил ответ. Код выхода не годится: при «узел недоступен» он тоже 0."""
    r = subprocess.run(["ping", "-n", "3", host], stdout=subprocess.PIPE)
    return b"TTL=" in r.stdout


def speed() -> float:
    """Мбит/с; 0 — не скачалось."""
    code, text = curl(SPEED_URL, "-w", "%{speed_download}")
    return 0 if code else float(text.replace(",", ".")) * 8 / 1e6


def router_config(ipv6, only_targets: bool) -> dict:
    """TUN и DNS — из конфига XrayHub, вместо слотов — router. only_targets — в TUN только адреса проверки."""
    from engine.singbox import config as singbox_config
    from engine.singbox.layout import Layout
    base = singbox_config.config(Layout(1, "check", 1, SECRET), [], 1, SECRET, ipv6=ipv6)
    inbound = base["inbounds"][0]
    if only_targets:
        inbound |= {"route_address": [f"{TCP_TARGET}/32", f"{UDP_TARGET}/32"], "strict_route": False}
        inbound.pop("route_exclude_address", None)
    return {"log": {"level": "warn", "timestamp": True}, "dns": base["dns"], "inbounds": [inbound],
            "outbounds": [{"type": "xrayhub", "tag": "router"}, {"type": "direct", "tag": "direct"}],
            "route": {"auto_detect_interface": True, "find_process": True, "final": "router",
                      "rules": [{"action": "sniff"}, {"protocol": "dns", "action": "hijack-dns"}],
                      "default_domain_resolver": "local"},
            "experimental": {"cache_file": {"enabled": True, "path": "cache.db", "store_fakeip": True}}}


def start_hub(xray: str, work: Path) -> tuple[subprocess.Popen, int]:
    """Хаб с конфигом XrayHub: пользователи групп g1 и g2 — напрямую."""
    from common import loopback
    from engine.xray import config as xray_config
    port, users = loopback.free_port(), ["port-g1", "port-g2"]
    c = xray_config.hub_config(loopback.free_port(), port, SECRET, "warning")
    c["inbounds"][-1]["settings"]["clients"] += xray_config.hub_inbound(port, users, SECRET)["settings"]["clients"]
    c["routing"]["rules"].append({"type": "field", "inboundTag": ["hub"], "user": users, "outboundTag": "direct"})
    (work / "xray.json").write_text(json.dumps(c, indent=1), "utf-8")
    with (work / "xray.log").open("w", encoding="utf-8") as log:
        proc = subprocess.Popen([xray, "run", "-c", str(work / "xray.json")], stdout=log, stderr=subprocess.STDOUT)
    end = time.perf_counter() + 10
    while not loopback.listening(port):
        if proc.poll() is not None or time.perf_counter() > end:
            raise OSError(f"xray не запустился, лог: {work / 'xray.log'}")
        time.sleep(0.1)
    return proc, port


def part1(start, work: Path) -> None:
    me = {"id": "me", "apps": [psutil.Process().exe()], "children": False}
    out("\n1. Первые соединения после запуска: программа правила — напрямую, остальные — отказ")
    probe = Probe()
    time.sleep(1)
    t = time.perf_counter()
    router = start(True)
    router.apply([me | DIRECT], BLOCK)
    router.wait("ready")
    ready = time.perf_counter()
    time.sleep(4)
    results = [(at - t, r) for at, r in probe.finish() if at >= t]
    bad = [f"{r} на {at:.2f} с" for at, r in results if r != "ok"]
    check(not bad, f"TUN поднят за {ready - t:.2f} с; соединений {len(results)}, "
                   f"неудачных {len(bad)} {bad[:5]} (ждём 0)")

    out("\n2. Потомки и папки: xhlaunch.exe → группа g1 (хаб xray), папка games → напрямую, остальные — отказ")
    jobs = Jobs(work)
    router.apply([{"id": "launch", "apps": [str(jobs.launcher)], "children": True} | group("g1"),
                  {"id": "games", "apps": [str(jobs.folder) + "\\"]} | DIRECT,
                  {"id": "own", "apps": ["xhown.exe"]} | BLOCK], BLOCK)
    jobs.child("child")
    jobs.grandchild("grandchild")
    jobs.left("left")
    jobs.orphan("orphan")
    jobs.alone("alone")
    jobs.alone("game", r"games\sub\xhgame.exe")
    jobs.alone("own", r"games\sub\xhown.exe")
    for name, want, text in (("child", "ok", "потомок"), ("grandchild", "ok", "внук через cmd.exe"),
                             ("left", "ok", "программа правила сразу завершилась"),
                             ("orphan", "ok", "программа правила завершилась за 2 с до соединения (ETW)"),
                             ("alone", "no", "тот же exe отдельно"), ("game", "ok", "exe из папки"),
                             ("own", "no", "exe из папки со своим правилом «Блокировать»")):
        got = jobs.result(name)
        check(got == want, f"{text}: {got} (ждём {want})")
    times = []
    for i in range(5):  # соединение сразу после завершения программы правила: успевает ли событие ETW
        t = time.perf_counter()
        jobs.left(f"left{i}")
        times.append(time.perf_counter() - t if jobs.result(f"left{i}") == "ok" else None)
    check(all(s is not None and s < 1 for s in times), "то же ещё 5 раз, от запуска до ответа: "
          + ", ".join("нет" if s is None else f"{s:.2f} с" for s in times) + " (ждём < 1 с)")
    check(not router.warnings, f"события ETW: {router.warnings or 'работают'}")

    out("\n3. Смена группы: закрываются только её соединения")
    port443 = {"id": "https", "ports": ["443"]} | DIRECT
    router.apply([port443, me | group("g1")], BLOCK)
    with socket.create_connection((TCP_TARGET, 80), 5) as mine, socket.create_connection((TCP_TARGET, 443), 5) as other:
        time.sleep(1)
        t = router.apply([port443, me | group("g2")], BLOCK)
        took = closed_after(mine, t, 3)
        check(took is not None, f"соединение правила закрыто через {'—' if took is None else f'{took * 1000:.0f} мс'}")
        check(closed_after(other, t, 1) is None, "соединение другого правила открыто")

    out("\n4. UDP: тот же сокет до, во время и после блокировки")
    router.apply([me | group("g1")], BLOCK)
    udp = Udp()
    time.sleep(2)
    check(bool(udp.answers), f"через хаб xray: ответов NTP за 2 с — {len(udp.answers)}")
    t = router.apply([me | BLOCK], BLOCK) + 0.3
    time.sleep(2)
    n = sum(a >= t for a in udp.answers)
    check(n == 0, f"«Блокировать»: ответов — {n} (ждём 0)")
    t = router.apply([me | DIRECT], BLOCK)
    time.sleep(3)
    first = udp.since(t)
    udp.stop = True
    check(first is not None and first < 1, "блокировка снята: "
          + ("ответов нет за 3 с" if first is None else f"первый ответ через {first:.2f} с") + " (ждём < 1 с)")

    out(f"\n5. Ping {TCP_TARGET}: решают «Все остальные»")
    for others, want, text in ((DIRECT, True, "напрямую"), (group("g1"), True, "через группу"),
                               (BLOCK, False, "блокировка"), (group("g1"), True, "блокировка снята")):
        router.apply([], others)
        got = ping(TCP_TARGET)
        check(got == want, f"{text}: {'ответ есть' if got else 'ответа нет'}")

    out("\n6. Сбой и выход")
    router.proc.kill()
    router.proc.wait(10)
    router = start(True)
    router.apply([me | DIRECT], BLOCK)
    router.wait("ready")
    check(not router.warnings and http_once() == "ok",
          f"запуск после аварийного завершения {router.warnings or ''}")
    code, sec = router.close()
    check(code == 0, f"выход: код {code}, {sec:.1f} с")


def part2(start) -> None:
    out("\n7. Весь трафик через TUN, «Все остальные» — напрямую")
    before = speed()
    router = start(False)
    router.apply([], DIRECT)
    router.wait("ready")
    time.sleep(2)
    subprocess.run(["ipconfig", "/flushdns"], stdout=subprocess.DEVNULL)
    ip = socket.gethostbyname(DOMAIN)
    check(ip.startswith(("198.18.", "198.19.")), f"DNS: {DOMAIN} → {ip} (ждём FakeIP 198.18.0.0/15)")
    check(curl(f"https://{DOMAIN}/")[0] == 0, f"https://{DOMAIN}/ напрямую")
    check(ping(DOMAIN), f"ping {DOMAIN} напрямую")
    proc = psutil.Process(router.proc.pid)
    cpu, t = sum(proc.cpu_times()[:2]), time.perf_counter()
    now = speed()
    load = 100 * (sum(proc.cpu_times()[:2]) - cpu) / (time.perf_counter() - t)
    check(now > 0, f"скорость: без TUN {before:.0f} Мбит/с, через TUN {now:.0f} Мбит/с, процессор {load:.0f} % ядра, "
                   f"память {proc.memory_info().rss / 1e6:.0f} МБ")
    router.apply([], group("g1"))
    check(curl(f"https://{DOMAIN}/")[0] == 0, f"https://{DOMAIN}/ через хаб xray")
    check(ping(DOMAIN), f"ping {DOMAIN} через группу")
    router.apply([{"id": "site", "domains": [DOMAIN]} | BLOCK], DIRECT)
    check(curl(f"https://{DOMAIN}/")[0] != 0, f"правило домена: {DOMAIN} заблокирован")
    check(curl("https://www.cloudflare.com/")[0] == 0, "другой сайт открывается")
    code, sec = router.close()
    check(code == 0, f"выход: код {code}, {sec:.1f} с")
    check(curl(f"https://{DOMAIN}/", "--retry", "5", "--retry-delay", "1", "--retry-all-errors")[0] == 0,
          "сеть после выхода работает")


def run(args: argparse.Namespace) -> None:
    from app.services.tun import _ipv6_mode
    work = Path(tempfile.mkdtemp(prefix="xh-router-"))
    out(f"Логи: {work}")
    out(subprocess.run([args.router, "version"], capture_output=True, text=True, encoding="utf-8").stdout.strip())
    version = subprocess.run([args.xray, "version"], capture_output=True, text=True, encoding="utf-8").stdout
    out(f"{version.partition(' (')[0]}: {args.xray}")
    hub, hub_port = start_hub(args.xray, work)
    started: list[Router] = []

    def start(only_targets: bool) -> Router:
        config = router_config(_ipv6_mode(), only_targets)
        # Защита по имени, как в XrayHub: путь бывает относительным или ссылкой, процесс виден под полным.
        started.append(Router(args.router, config, work, hub_port, [Path(args.xray).name]))
        return started[-1]

    try:
        part1(start, work)
        if not args.part1:
            part2(start)
    finally:
        for r in started:
            r.close()
        hub.kill()
    out(f"\nНе прошло: {len(failed)}" if failed else "\nВсё прошло")


def main() -> None:
    from engine import exes
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", default="")
    ap.add_argument("--xray", default="")
    ap.add_argument("--part1", action="store_true", help="без проверки со всем трафиком через TUN")
    args = ap.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():
        elevate()
        return
    RESULT.unlink(missing_ok=True)
    near = [HERE / "xrayhub-router.exe", ROOT / "router" / "build" / "xrayhub-router.exe"]
    args.router = args.router or next((str(p) for p in near if p.is_file()), "")
    args.xray = args.xray or exes.find_exe("xray", "")
    for name, path in (("xrayhub-router", args.router), ("xray", args.xray)):
        if not Path(path).is_file():
            out(f"Не найден {name}.exe ({path or 'путь не задан'}): укажите --{name.removeprefix('xrayhub-')}")
            return
    run(args)


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # noqa: BLE001 — в окно и в файл
        out(traceback.format_exc())
    if ctypes.windll.shell32.IsUserAnAdmin():
        input("\nГотово. Enter — закрыть окно.")
