"""Проверка на Windows кодом XrayHub: «Восстанавливать UDP после разблокировки» и дочерний процесс при «Блокировать
соединения до определения программы».

Работают настоящие Routing, Children (дерево процессов Windows), Tun и LiveRules; правила — в Store во временном
каталоге (state.json пользователя не читается). sing-box и хаб xray скрипт запускает сам, с конфигами из кода
XrayHub; в TUN идут только 1.1.1.1 (TCP, curl) и 162.159.200.123 (UDP, NTP time.cloudflare.com), остальной трафик
компьютера не трогается.

Маршрутизацию в запущенном XrayHub выключить. Права администратора (TUN) скрипт запросит сам. Результат — в окне
и в check_xrayhub.txt рядом со скриптом.
    python scripts\\check_xrayhub.py [--singbox C:\\путь\\sing-box.exe] [--xray C:\\путь\\xray.exe]
sing-box.exe и xray.exe без пути ищутся, как в XrayHub (корень, bin\\<имя>\\, core\\, PATH; sing-box — и рядом
с xray), затем в lib\\<имя>-*\\.
"""
import argparse
import copy
import ctypes
import json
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
ROOT = HERE.parent  # корень XrayHub: код проекта и ядра
sys.path.insert(0, str(ROOT))

TCP_TARGET, UDP_TARGET = "1.1.1.1", "162.159.200.123"
URL = f"http://{TCP_TARGET}/"
CURL = shutil.which("curl.exe") or r"C:\Windows\System32\curl.exe"
RESULT = HERE / "check_xrayhub.txt"
PYTHON = psutil.Process().name()  # UDP-клиент и родитель потомков — этот процесс (у venv — сам интерпретатор)
HUB, API, SECRET = 47391, 47392, "check"  # 127.0.0.1: вход хаба xray, Clash API sing-box


def out(text: str = "") -> None:
    print(text, flush=True)
    with RESULT.open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def mark(ok: bool) -> str:
    return "OK  " if ok else "НЕТ "


def find_exe(arg: str, name: str, near: str = "") -> str:
    """Путь из аргумента, иначе — как ищет XrayHub (engine.exes.find_exe), затем lib\\<name>-*\\."""
    from engine import exes
    if arg:
        return arg
    return exes.find_exe(name, near) or next((str(p) for p in sorted(ROOT.glob(f"lib/{name}-*/{name}.exe"))), "")


def elevate() -> None:
    command = subprocess.list2cmdline([sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]])
    out("Нет прав администратора — открываю окно с правами (подтвердите запрос UAC). Результат будет там.")
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f'/k "{command}"', str(HERE), 1) <= 32:
        out("Права администратора не получены — TUN без них не запустить.")


def start(exe: str, args: list[str], log_path: Path) -> subprocess.Popen:
    log = log_path.open("w", encoding="utf-8")
    return subprocess.Popen([exe, *args], stdout=log, stderr=subprocess.STDOUT)


def stop(proc: subprocess.Popen | None) -> None:
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


def tun_config(config: dict) -> dict:
    """Конфиг XrayHub, но в TUN — только адреса проверки, без strict_route; лог — info."""
    c = copy.deepcopy(config)
    ib = c["inbounds"][0]
    ib.update(route_address=[f"{TCP_TARGET}/32", f"{UDP_TARGET}/32"], strict_route=False)
    ib.pop("route_exclude_address", None)
    c["log"] = {"level": "info"}
    return c


class Router:
    """Вместо Router XrayHub: тот же конфиг, но в TUN — только два адреса проверки (route_address), без
    strict_route. Запуск — синхронно, затем выбор selector (как Tun._select по событию запуска)."""

    def __init__(self, exe: str, config_path: Path) -> None:
        from engine.singbox.program import ClashApi
        self.exe, self.path, self.api, self.declined = exe, config_path, None, False
        self.config: dict | None = None
        self.proc: subprocess.Popen | None = None
        self.tun = None
        self._api = ClashApi(API, SECRET)

    def apply(self, config: dict | None) -> None:
        if config == self.config:
            return
        stop(self.proc)
        self.api, self.config = None, config
        if config is None:
            return
        self.path.write_text(json.dumps(tun_config(config), indent=1), "utf-8")
        self.proc = start(self.exe, ["run", "--disable-color", "-c", str(self.path), "-D", str(self.path.parent)],
                          self.path.with_name("sing-box.log"))
        for _ in range(100):
            time.sleep(0.2)
            try:
                self._api.connections()
                break
            except Exception:  # noqa: BLE001 — API ещё не поднялся
                if self.proc.poll() is not None:
                    raise OSError(f"sing-box завершился, лог: {self.path.with_name('sing-box.log')}")
        self.api = self._api
        time.sleep(1.5)  # TUN и маршруты
        self.tun._select()

    def stop(self) -> None:
        stop(self.proc)

    close = stop


class Ports:
    """Вместо Ports XrayHub: хаб xray запущен скриптом, групп нет (цели — «Напрямую» и «Блокировать»)."""
    hub_port, secret = HUB, "check-hub-secret"

    def set_app_users(self, users) -> None:
        pass

    def set_port_rules(self, rules) -> None:
        pass

    def push(self) -> set:
        return set()

    def route_up(self, g) -> bool:
        return False


class Udp:
    """Один UDP-сокет шлёт запрос NTP раз в 0,1–0,2 с; answers — моменты ответов (perf_counter)."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(0.1)
        self.answers: list[float] = []
        self.stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        query = b"\x1b" + bytes(47)
        while not self.stop:
            try:
                self.sock.sendto(query, (UDP_TARGET, 123))
                self.sock.recvfrom(512)
                self.answers.append(time.perf_counter())
            except OSError:
                pass
            time.sleep(0.1)

    def since(self, t: float) -> float | None:
        return next((a - t for a in self.answers if a >= t), None)

    def count(self, t0: float, t1: float) -> int:
        return sum(t0 <= a < t1 for a in self.answers)


def curl(exe: Path, retries: int = 0) -> tuple[int, float, str]:
    """(код выхода, секунды, http_code). retries — повторы раз в 1 с при любой ошибке."""
    extra = ["--retry", str(retries), "--retry-delay", "1", "--retry-all-errors"] if retries else []
    t = time.perf_counter()
    r = subprocess.run([str(exe), "-s", "-o", "NUL", "-w", "%{http_code}", "--connect-timeout", "3", *extra, URL],
                       capture_output=True, text=True)
    return r.returncode, time.perf_counter() - t, r.stdout.strip()


def run(args) -> None:
    from app.services.children import Children
    from app.services.routing import Routing
    from app.services.tun import Tun
    from app.state.models import BLOCK, DIRECT, Rule
    from app.state.store import Store
    from common.events import Event
    from common import loopback
    from engine.singbox import layout
    from engine.xray import config as xray_config

    work = Path(tempfile.mkdtemp(prefix="xh-check-"))
    store = Store(work / "state")
    s = store.settings
    s.routing_enabled, s.singbox_path, s.xray_path = True, args.singbox, args.xray
    s.clash_api_port, s.clash_api_secret = API, SECRET
    s.children, s.block_unknown = True, False
    if args.poll:
        s.process_poll = args.poll
    poll = s.process_poll
    out(f"Интервал проверки процессов — {poll:g} с")
    closing = threading.Event()  # после проверок: ошибки очереди tun при остановке не показываются

    def events(kind, *a) -> None:
        if kind == Event.ERROR and not closing.is_set():
            out(f"   [ошибка] {a}")

    tun = Tun(s, store.singbox_config, events, lambda: out("   [UAC отклонён]"))
    router = Router(args.singbox, store.singbox_config)
    router.tun, tun._router = tun, router
    lock = threading.Lock()
    routing: Routing

    def sync() -> None:
        with lock:
            routing.sync()

    children = Children(sync, tun.set_known, events)
    routing = Routing(store, Ports(), tun, children)

    def settle(sec: float = 1.5) -> None:
        """sync, применение в пуле tun, перечитывание rule-set и закрытие соединений (live._RELOAD)."""
        sync()
        tun._pool.submit(lambda: None).result()
        time.sleep(sec)

    def refused() -> int:
        conns = (router.api.connections().get("connections") or []) if router.api else []
        return sum((c.get("chains") or [""])[0] == layout.REFUSE for c in conns)

    xcfg = xray_config.hub_config(loopback.free_port(), HUB, Ports.secret, "info")
    (work / "xray.json").write_text(json.dumps(xcfg, indent=1), "utf-8")
    xp = start(args.xray, ["run", "-c", str(work / "xray.json")], work / "xray.log")
    rule = Rule("check", [PYTHON], action=DIRECT, children=True)
    store.rules.put(rule)
    try:
        s.revive_udp = True
        settle(0.5)
        out(f"Логи: {work}; правило «check» — {PYTHON}\n")
        out("1. «Восстанавливать UDP после разблокировки» включено")
        udp = Udp()
        time.sleep(2)
        out(f"   {mark(len(udp.answers) > 0)}правило «Напрямую»: ответов NTP за 2 с — {len(udp.answers)} (ждём > 0)")
        rule.action = BLOCK
        settle()
        t = time.perf_counter()
        time.sleep(2)
        n, ref = udp.count(t, time.perf_counter()), refused()
        out(f"   {mark(n == 0 and ref > 0)}«Блокировать»: ответов за 2 с — {n} (ждём 0), "
            f"сеансов отказа — {ref} (ждём ≥ 1)")
        rule.action = DIRECT
        t = time.perf_counter()
        settle(0)
        time.sleep(4)
        first = udp.since(t)
        out(f"   {mark(first is not None and first < 0.8)}снятие блокировки: тот же сокет — "
            f"{'ответов нет за 4 с' if first is None else f'первый ответ через {first:.2f} с'} "
            "(ждём ~0,3–0,6 с; 1–1,2 с — sing-box перечитал файл позже 0,3 с)")
        udp.stop = True

        out("\n2. То же, настройка выключена (контроль)")
        s.revive_udp = False
        rule.action = BLOCK
        settle()
        udp = Udp()
        time.sleep(2)
        n, ref = len(udp.answers), refused()
        out(f"   {mark(n == 0 and ref == 0)}«Блокировать»: ответов — {n} (ждём 0), "
            f"сеансов отказа — {ref} (ждём 0: reject)")
        rule.action = DIRECT
        t = time.perf_counter()
        settle(0)
        time.sleep(4)
        first = udp.since(t)
        out(f"   {mark(first is None)}снятие блокировки: тот же сокет — "
            f"{'ответов нет за 4 с' if first is None else f'ответ через {first:.2f} с'} (ждём «нет»: сокет глух)")
        udp.stop = True

        out(f"\n3. Дочерний процесс: правило «check» ({PYTHON}, «Включая дочерние процессы»), потомки — копии curl.exe")
        names = ["xhchild0.exe", "xhchild.exe", "xhchild1.exe"]
        for n in names:
            shutil.copy(CURL, work / n)
        rule.action, store.rules.others.action = BLOCK, DIRECT
        settle()
        code, sec, http = curl(work / names[0])
        out(f"   {mark(code == 0)}отказ неизвестным выключен, правило «Блокировать», «Все остальные» — «Напрямую»: "
            f"первое соединение нового потомка — код {code}, {sec:.2f} с, HTTP {http} (ждём 0: ушло в «Все остальные»)")
        s.block_unknown = True
        settle()
        seen: dict[str, float] = {}

        def watch(name: str, t0: float, done: threading.Event) -> None:
            while not done.is_set():
                if name in routing._inherited.get(rule.id, []):
                    seen[name] = time.perf_counter() - t0
                    return
                time.sleep(0.02)

        def child(name: str, retries: int) -> tuple[int, float, str]:
            done = threading.Event()
            threading.Thread(target=watch, args=(name, time.perf_counter(), done), daemon=True).start()
            r = curl(work / name, retries)
            done.set()
            return r

        retries = int(poll) + 3
        code, sec, http = child(names[1], retries)
        got = seen.get(names[1])
        out(f"   {mark(code != 0)}отказ неизвестным включён: потомок с {retries} повторами — код {code}, {sec:.2f} с "
            "(ждём не 0: отказ, а не «Все остальные», затем «Блокировать» правила)")
        out(f"   {mark(got is not None)}имя потомка в правиле через "
            f"{'— не попало' if got is None else f'{got:.2f} с'} после запуска (ждём < {poll + 0.5:g} с)")
        rule.action, store.rules.others.action = DIRECT, BLOCK
        settle()
        code, sec, http = curl(work / names[1])
        out(f"   {mark(code == 0)}правило «Напрямую», «Все остальные» — «Блокировать»: тот же потомок снова — "
            f"код {code}, "
            f"{sec:.2f} с (ждём 0: имя в правиле, пока жив родитель)")
        code, sec, http = child(names[2], retries)
        got = seen.get(names[2])
        out(f"   {mark(code == 0)}новый потомок с повторами — код {code}, {sec:.2f} с, имя в правиле через "
            f"{'—' if got is None else f'{got:.2f} с'} (ждём 0 за ~{poll + 1:g} с: пока потомок не в правиле — отказ, повтор — по правилу)")
        out("\nВ xray.log «blocked by a finalrule» — отказ UDP в xray; sing-box.log — рядом с config.json.")
    finally:
        closing.set()
        children.close()
        tun._pool.submit(lambda: None).result()
        router.stop()
        stop(xp)
        tun._pool.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--singbox", default="")
    ap.add_argument("--xray", default="")
    ap.add_argument("--poll", type=float, default=0, help="опрос процессов, с (по умолчанию — как в XrayHub)")
    args = ap.parse_args()
    out(f"Результат пишется и в {RESULT}")
    if not (ROOT / "app" / "services" / "children.py").is_file():
        out(f"Скрипт должен лежать в scripts\\ XrayHub: нет {ROOT}\\app\\services\\children.py")
        return
    if not ctypes.windll.shell32.IsUserAnAdmin():
        elevate()
        return
    args.xray = find_exe(args.xray, "xray")
    args.singbox = find_exe(args.singbox, "sing-box", args.xray)
    for name, path in (("sing-box", args.singbox), ("xray", args.xray)):
        if not Path(path).is_file():
            out(f"Не найден {name}.exe ({path or 'путь не задан'}): укажите --{name.replace('-', '')}")
            return
    run(args)


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # noqa: BLE001 — в окно и в файл
        out(traceback.format_exc())
    if ctypes.windll.shell32.IsUserAnAdmin():
        input("\nГотово. Enter — закрыть окно.")
