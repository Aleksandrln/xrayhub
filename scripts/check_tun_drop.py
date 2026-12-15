"""Проверка на Windows отказа неизвестным программам в sing-box TUN.

По умолчанию — устройство XrayHub: sniff первым правилом, отказ после него. TCP — reject: сброс, новое подключение
после разблокировки проходит. UDP — в хаб xray под пользователем «refuse» (freedom с блоком держит сеанс): после
разблокировки сеанс закрывается через Clash API, и тот же сокет снова получает ответы.
--first-rule — прежняя проверка: отказ первым правилом (pre-match), повтор SYN после разблокировки.

Маршрутизация в XrayHub выключена. Права администратора (TUN) скрипт запросит сам. Результат — в окне и в файле
check_tun_drop.txt рядом со скриптом; окно закрывается по Enter.
    python check_tun_drop.py [C:\\путь\\к\\sing-box.exe] [--xray C:\\путь\\к\\xray.exe] [--stack mixed|system|gvisor]
    python check_tun_drop.py [sing-box.exe] --first-rule [--method drop|default]
sing-box.exe и xray.exe без пути ищутся рядом со скриптом и в корне XrayHub (каталог выше), в bin\\<имя>\\,
lib\\<имя>-*\\ и в PATH.

В TUN идёт только 1.1.1.1 (route_address), остальной трафик компьютера не трогается. Клиенты — curl.exe Windows (TCP)
и сам скрипт (UDP: DNS-запросы к 1.1.1.1:53 из одного сокета); отказ — только им, пока их имён нет в rule-set «known».
"""
import argparse
import ctypes
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path

TARGET = "1.1.1.1"
URL = f"http://{TARGET}/"
CURL = shutil.which("curl.exe") or r"C:\Windows\System32\curl.exe"
RESULT = Path(__file__).resolve().with_name("check_tun_drop.txt")
PYTHON = Path(sys.executable).name  # UDP-клиент — этот процесс
HUB, API, SECRET = 47391, 47392, "check"  # порты на 127.0.0.1: вход хаба xray, Clash API sing-box


def out(text: str = "") -> None:
    """В окно и в файл результата: окно может закрыться, файл останется."""
    print(text, flush=True)
    with RESULT.open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def write_known(path: Path, names: list[str]) -> None:
    """Rule-set «known»: известные имена. Пустой список sing-box не примет — вместо него имя, которого нет."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 3, "rules": [{"process_name": names or ["__nobody__.exe"]}]}), "utf-8")
    os.replace(tmp, path)


def config(known: Path, stack: str, method: str) -> dict:
    return {
        "log": {"level": "debug"},
        "inbounds": [{"type": "tun", "tag": "tun-in", "address": ["172.19.0.1/30"], "auto_route": True,
                      "strict_route": False, "route_address": [f"{TARGET}/32"], "stack": stack}],
        "outbounds": [{"type": "direct", "tag": "direct"}],
        "route": {
            "auto_detect_interface": True, "find_process": True,
            "rule_set": [{"type": "local", "tag": "known", "format": "source", "path": str(known)}],
            "rules": [
                {"type": "logical", "mode": "and",
                 "rules": [{"process_name": ["curl.exe"]}, {"rule_set": "known", "invert": True}],
                 "action": "reject", "method": method},
                {"action": "sniff"},
            ],
            "final": "direct",
        },
    }


def curl(timeout: float) -> tuple[int, float, str]:
    """(код выхода curl, секунды до конца, «time_connect http_code»). 28 — тайм-аут подключения, 52/56 — соединение
    установилось и оборвалось."""
    t = time.perf_counter()
    r = subprocess.run([CURL, "-s", "-o", "NUL", "-w", "%{time_connect} %{http_code}", "--connect-timeout",
                        str(timeout), URL], capture_output=True, text=True)
    return r.returncode, time.perf_counter() - t, r.stdout.strip()


def wait_reload(known: Path, names: list[str]) -> float:
    """Записать known и ждать, пока sing-box его применит: новый curl каждые 50 мс с коротким тайм-аутом.
    Возвращает секунды от записи до первого прошедшего curl (с curl.exe в known) или до первого отброшенного."""
    write_known(known, names)
    t = time.perf_counter()
    want_pass = "curl.exe" in names
    while time.perf_counter() - t < 10:
        code, _, _ = curl(0.25)
        if (code == 0) == want_pass:
            return time.perf_counter() - t
        time.sleep(0.05)
    return -1.0


def find_exe(arg: str, name: str) -> str:
    """Путь из аргумента, иначе <name>.exe рядом со скриптом и каталогом выше, в bin\\<name>, lib\\<name>-*, в PATH."""
    if arg:
        return arg
    here = Path(__file__).resolve().parent
    found = [p for d in (here, here.parent) for p in (d / f"{name}.exe", d / "bin" / name / f"{name}.exe",
                                                       *sorted(d.glob(f"lib/{name}-*/{name}.exe")))]
    return next((str(p) for p in found if p.is_file()), shutil.which(f"{name}.exe") or "")


def elevate() -> None:
    """Окно с правами администратора (запрос UAC) через cmd /k: оно не закроется, даже если Python там не
    запустится (например, диск подключён только для обычного пользователя)."""
    script = Path(__file__).resolve()
    command = subprocess.list2cmdline([sys.executable, str(script), *sys.argv[1:]])
    out("Нет прав администратора — открываю окно с правами (подтвердите запрос UAC). Результат будет там.")
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f'/k "{command}"', str(script.parent), 1) <= 32:
        out("Права администратора не получены — TUN без них не запустить.")


def layout_config(known: Path, stack: str, user_id: str) -> dict:
    """Как у XrayHub: sniff первым; неизвестной программе UDP — в хаб xray (outbound refuse), остальное — reject."""
    unknown = [{"process_name": ["curl.exe", PYTHON]}, {"rule_set": "known", "invert": True}]
    return {
        "log": {"level": "debug"},
        "inbounds": [{"type": "tun", "tag": "tun-in", "address": ["172.19.0.1/30"], "auto_route": True,
                      "strict_route": False, "route_address": [f"{TARGET}/32"], "stack": stack}],
        "outbounds": [{"type": "direct", "tag": "direct"},
                      {"type": "vless", "tag": "refuse", "server": "127.0.0.1", "server_port": HUB, "uuid": user_id,
                       "packet_encoding": "xudp"}],
        "route": {
            "auto_detect_interface": True, "find_process": True,
            "rule_set": [{"type": "local", "tag": "known", "format": "source", "path": str(known)}],
            "rules": [
                {"action": "sniff"},
                {"type": "logical", "mode": "and", "rules": [*unknown, {"network": ["udp"]}],
                 "action": "route", "outbound": "refuse"},
                {"type": "logical", "mode": "and", "rules": unknown, "action": "reject"},
            ],
            "final": "direct",
        },
        "experimental": {"clash_api": {"external_controller": f"127.0.0.1:{API}", "secret": SECRET}},
    }


def xray_config(user_id: str) -> dict:
    """Как хаб XrayHub (engine/xray/config.hub_config): пользователь refuse → freedom с блоком."""
    return {
        "log": {"loglevel": "info"},
        "inbounds": [{"tag": "hub", "listen": "127.0.0.1", "port": HUB, "protocol": "vless",
                      "settings": {"decryption": "none", "clients": [{"id": user_id, "email": "refuse"}]}}],
        "outbounds": [{"tag": "block", "protocol": "blackhole"},
                      {"tag": "refuse", "protocol": "freedom",
                       "settings": {"redirect": "127.0.0.1:9", "finalRules": [{"action": "block"}]}}],
        "routing": {"rules": [{"ruleTag": "refuse", "inboundTag": ["hub"], "user": ["refuse"],
                               "outboundTag": "refuse"}]},
    }


def clash(method: str, path: str) -> dict:
    """Clash API sing-box напрямую (http.client): urllib пошёл бы через системный прокси."""
    c = http.client.HTTPConnection("127.0.0.1", API, timeout=5)
    c.request(method, path, headers={"Authorization": f"Bearer {SECRET}"})
    body = c.getresponse().read()
    return json.loads(body) if body else {}


def refused() -> list[dict]:
    return [c for c in clash("GET", "/connections").get("connections") or [] if c.get("chains") == ["refuse"]]


class Udp:
    """Один UDP-сокет шлёт DNS-запрос к 1.1.1.1:53 каждые 0,2 с; answers — моменты ответов (perf_counter)."""

    def __init__(self) -> None:
        import socket
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(0.2)
        self.answers: list[float] = []
        self.stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        query = bytes.fromhex("abcd01000001000000000000") + b"\x07example\x03com\x00" + b"\x00\x01\x00\x01"
        while not self.stop:
            try:
                self.sock.sendto(query, (TARGET, 53))
                self.sock.recvfrom(512)
                self.answers.append(time.perf_counter())
            except OSError:
                pass
            time.sleep(0.2)

    def since(self, t: float) -> float | None:
        """Секунды от t до первого ответа после t; None — ответов нет."""
        return next((a - t for a in self.answers if a >= t), None)


def start(exe: str, args: list[str], log_path: Path, ready: str) -> tuple[subprocess.Popen, threading.Event]:
    """Процесс с выводом в log_path; событие — строка ready в выводе."""
    log = log_path.open("w", encoding="utf-8")
    seen = threading.Event()
    proc = subprocess.Popen([exe, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")

    def read() -> None:
        for line in proc.stdout:
            log.write(line)
            log.flush()
            if ready in line:
                seen.set()
        log.close()

    threading.Thread(target=read, daemon=True).start()
    return proc, seen


def stop(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()


def check_layout(args, work: Path) -> None:
    """Устройство XrayHub: TCP — reject после sniff, UDP — хаб xray и закрытие сеанса через Clash API."""
    xray = find_exe(args.xray, "xray")
    if not Path(xray).is_file():
        out(f"Не найден xray.exe ({xray or 'путь не задан'}): укажите --xray")
        return
    user_id = str(uuid.uuid4())
    known = work / "known.json"
    write_known(known, ["curl.exe", PYTHON])
    (work / "config.json").write_text(json.dumps(layout_config(known, args.stack, user_id), indent=1), "utf-8")
    (work / "xray.json").write_text(json.dumps(xray_config(user_id), indent=1), "utf-8")
    xp, x_ready = start(xray, ["run", "-c", str(work / "xray.json")], work / "xray.log", "started")
    sp, s_ready = start(args.singbox, ["run", "--disable-color", "-c", str(work / "config.json"), "-D", str(work)],
                        work / "sing-box.log", "sing-box started")
    try:
        if not x_ready.wait(20) or not s_ready.wait(20):
            out(f"xray или sing-box не запустился за 20 с, логи: {work}")
            return
        time.sleep(2)
        out(f"Устройство XrayHub: sing-box {args.stack}, клиенты curl.exe и {PYTHON}, логи: {work}\n")

        code, sec, res = curl(5)
        out(f"1. TCP, curl.exe известен: код {code}, {sec:.2f} с, {res}  (ждём 0 — путь через TUN работает)")
        t = wait_reload(known, [PYTHON])
        out(f"2. Перечитывание known (curl.exe убран): {t:.2f} с")
        code, sec, res = curl(6)
        verdict = ("сброс после установки соединения — так и задумано" if code in (52, 56) else
                   "отказано в подключении (RST до установки)" if code == 7 else
                   "отброшено молча — плохо: повторы SYN ждут тайм-аута" if code == 28 else "непонятно, см. лог")
        out(f"3. TCP, curl.exe неизвестен: код {code}, {sec:.2f} с, {res} → {verdict}  (ждём быстро, не 28)")
        t = wait_reload(known, ["curl.exe", PYTHON])
        out(f"4. TCP после разблокировки: новое соединение прошло через {t:.2f} с после записи known"
            " (ждём ~0,1–0,5 с)\n")

        write_known(known, ["curl.exe"])
        time.sleep(1.5)
        udp = Udp()
        time.sleep(2)
        got = len(udp.answers)
        sessions = refused()
        out(f"5. UDP, {PYTHON} неизвестен: ответов за 2 с — {got} (ждём 0), сеансов отказа в Clash API — "
            f"{len(sessions)} (ждём 1)")
        write_known(known, ["curl.exe", PYTHON])
        t_known = time.perf_counter()
        time.sleep(3)
        late = udp.since(t_known)
        out(f"6. UDP, known записан, сеанс не закрыт: ответ через 3 с — "
            f"{'нет (сеанс держится — ждём так)' if late is None else f'есть, через {late:.2f} с'}")
        t_close = time.perf_counter()
        sessions = refused()
        for c in sessions:
            clash("DELETE", f"/connections/{c['id']}")
        time.sleep(3)
        first = udp.since(t_close)
        out(f"7. UDP, закрыто сеансов отказа: {len(sessions)}; тот же сокет — "
            f"{'ответов нет' if first is None else f'первый ответ через {first:.2f} с'}  (ждём ответ < 1 с)")
        udp.stop = True
        out("\nВ xray.log строки «blocked by a finalrule» — отказ в xray; в sing-box.log «outbound/vless[refuse]».")
    finally:
        stop(sp)
        stop(xp)


def check_first_rule(args, work: Path) -> None:
    """Прежняя проверка: отказ первым правилом (pre-match)."""
    known = work / "known.json"
    write_known(known, ["curl.exe"])
    (work / "config.json").write_text(json.dumps(config(known, args.stack, args.method), indent=1), "utf-8")
    proc, started = start(args.singbox, ["run", "--disable-color", "-c", str(work / "config.json"), "-D", str(work)],
                          work / "sing-box.log", "sing-box started")
    try:
        if not started.wait(20):
            out(f"sing-box не запустился за 20 с, лог: {work / 'sing-box.log'}")
            return
        time.sleep(2)
        out(f"sing-box {args.stack}, {args.method}, лог: {work / 'sing-box.log'}\n")

        code, sec, res = curl(5)
        out(f"0. curl.exe известен: код {code}, {sec:.2f} с, {res}  (ждём 0 — путь через TUN работает)")

        t = wait_reload(known, [])
        out(f"1. Перечитывание known (curl.exe убран): {t:.2f} с")
        code, sec, res = curl(6)
        verdict = ("отброшено до установки TCP (молча)" if code == 28 else
                   "отклонено до установки TCP (RST: «отказано в подключении»)" if code == 7 else
                   "соединение установилось и оборвалось" if code in (52, 56) else "непонятно, см. лог")
        out(f"2. curl.exe неизвестен: код {code}, {sec:.2f} с, {res} → {verdict}")

        write_known(known, [])
        time.sleep(1.5)
        box: dict = {}
        th = threading.Thread(target=lambda: box.update(r=curl(30)))
        th.start()
        time.sleep(0.3)
        write_known(known, ["curl.exe"])
        th.join()
        code, sec, res = box["r"]
        out(f"3. Разблокировка через 0,3 с после старта curl, то же соединение: код {code}, {sec:.1f} с, {res}"
            " (0 за 1–3 с — повтор SYN прошёл; 28 за 30 с — sing-box помнит решение по соединению)")
        code, sec, res = curl(5)
        out(f"   Новое соединение после этого: код {code}, {sec:.2f} с (ждём 0)")

        t = wait_reload(known, ["curl.exe"])
        out(f"4. Перечитывание known (curl.exe добавлен): {t:.2f} с")
        out("\nВ логе sing-box: строки «pre-match[0]» — отброшено до установки соединения; «match[0]» после "
            "«inbound connection» — после.")
    finally:
        stop(proc)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("singbox", nargs="?", default="")
    ap.add_argument("--xray", default="")
    ap.add_argument("--stack", default="mixed")
    ap.add_argument("--first-rule", action="store_true", help="прежняя проверка: отказ первым правилом")
    ap.add_argument("--method", default="drop", help="для --first-rule: drop — молча, default — сброс (RST)")
    args = ap.parse_args()
    out(f"Результат пишется и в {RESULT}")
    if not ctypes.windll.shell32.IsUserAnAdmin():
        elevate()
        return
    args.singbox = find_exe(args.singbox, "sing-box")
    if not Path(args.singbox).is_file():
        out(f"Не найден sing-box.exe ({args.singbox or 'путь не задан'}): укажите путь первым аргументом")
        return
    out(subprocess.run(["netsh", "interface", "tcp", "show", "global"], capture_output=True, text=True,
                       encoding="oem").stdout)
    work = Path(tempfile.mkdtemp(prefix="xh-drop-"))
    (check_first_rule if args.first_rule else check_layout)(args, work)


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # ошибка, в том числе аргументов, — в окно и в файл
        out(traceback.format_exc())
    if ctypes.windll.shell32.IsUserAnAdmin():
        input("\nГотово. Enter — закрыть окно.")
