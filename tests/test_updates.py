"""Обновление программы: ответ releases/latest и releases (pre-release), проверка, скачивание со сверкой
SHA-256 (file:// вместо сети), коды ответа (HttpStatus)."""
from __future__ import annotations

import contextlib
import hashlib
import json
import sys

import pytest

from app.services import updates
from app.state.store import Store
from common import fetch
from common.runtime.guard import Guard
from common.texts import T
from common.threads import ThreadPool
from fakes import loaded
from gui.pages import about
from helpers import run_now


def _answer(version: str, *names: str, digest: bool = True) -> str:
    assets = [{"name": n, "browser_download_url": f"https://example.invalid/{n}",
               **({"digest": f"sha256:{n}"} if digest else {})} for n in names]
    return json.dumps({"tag_name": f"v{version}", "html_url": f"https://example.invalid/v{version}", "assets": assets})


def test_parse_release():
    """MSI языка установки, нет — en-US; без digest или копия не из MSI — только страница релиза."""
    body = _answer("0.2.0", "XrayHub-0.2.0-ru-RU.msi", "XrayHub-0.2.0-en-US.msi")
    r = updates._parse_release(body, None, "ru-RU")
    assert (r.version, r.msi, r.sha256) == ("0.2.0", "https://example.invalid/XrayHub-0.2.0-ru-RU.msi",
                                            "XrayHub-0.2.0-ru-RU.msi")
    assert updates._parse_release(body, None, "de-DE").msi.endswith("en-US.msi")
    assert updates._parse_release(body, None, "") == updates._Release("0.2.0", "https://example.invalid/v0.2.0")
    assert updates._parse_release(_answer("0.2.0", "XrayHub-0.2.0-ru-RU.msi", digest=False), None, "ru-RU").msi == ""
    assert updates._number("v0.10.0") > updates._number("0.9.9") and updates._number("x") == ()


def test_news():
    """Первое предложение каждого пункта первого списка без разметки; без списка — первый абзац; пусто — ничего."""
    notes = """## Что нового

- **Группа без порта.** Правилам порт больше не нужен.
- Окно принимает `vless://` и [ссылки](https://x/y).
  - вложенный
* %s

## Исправлено

- Не попадает.
""" % ("слово " * 40)
    *news, long = updates._news(notes.replace("\n", "\r\n"))
    assert news == ["Группа без порта", "Окно принимает vless:// и ссылки"]
    assert long.endswith("слово …") and len(long) <= updates._NEWS_WIDTH
    assert updates._news("# 1.0\n\nПервый выпуск. Подробности ниже.") == ("Первый выпуск",)
    assert updates._news("") == ()
    body = json.dumps(json.loads(_answer("0.2.0", "XrayHub-0.2.0-ru-RU.msi")) | {"body": "- Новое"})
    r = updates._parse_release(body, None, "ru-RU")
    assert r.msi and r.news == updates._parse_release(body, None, "").news == ("Новое",)


def test_question():
    """Вопрос: до _NEWS_MAX пунктов и сколько осталось; маршрутизация — предупреждение; нечего сказать — пусто."""
    assert about._question((), False) == "" and about._question((), True) == T.update.routing_ask
    text = about._question(tuple("abcdefg"), True)
    assert "• e\n" + T.update.more.format(n=2) in text and "• f" not in text and text.endswith(T.update.routing_ask)


def _updates(tmp_path, monkeypatch, body: str, culture: str = "ru-RU", port: int = 0, block=lambda: None):
    events = []
    store = Store(tmp_path)
    u = updates.Updates(store, lambda kind, *args: events.append((kind, *args)),
                        lambda: contextlib.nullcontext(port) if port else None, block)
    u.version = "0.1.0"
    monkeypatch.setattr(ThreadPool, "submit", run_now)
    monkeypatch.setattr(u, "_culture", lambda: culture)
    monkeypatch.setattr(updates, "fetch", lambda url, parse, headers, port=0: parse(body, None))
    monkeypatch.setattr(updates, "_DOWNLOADS", tmp_path / "dl")
    return u, store, events


def test_check(tmp_path, monkeypatch):
    """Новее — AVAILABLE, время проверки в state.json; та же — LATEST; due — раз в сутки и не при найденной."""
    u, store, events = _updates(tmp_path, monkeypatch, _answer("0.1.0"))
    assert u.due()
    u.check(auto=True)
    assert u.state == updates.LATEST and u.release is None and events[-1] == ("update", True)
    assert store.update_checked and not u.due()
    assert loaded(tmp_path).update_checked == store.update_checked
    u, store, _ = _updates(tmp_path, monkeypatch, _answer("0.2.0", "XrayHub-0.2.0-ru-RU.msi"))
    u.check()
    assert u.state == updates.AVAILABLE and u.release.version == "0.2.0"
    store.update_checked = 0
    assert not u.due()


def test_check_prerelease(tmp_path, monkeypatch):
    """Settings.debug — наибольшая версия из всех релизов при любом порядке; без него — releases/latest."""
    latest = _answer("0.2.0", "XrayHub-0.2.0-ru-RU.msi")
    every = [_answer(v, f"XrayHub-{v}-ru-RU.msi") for v in ("0.9.0", "0.10.0", "0.11.0-rc1", "0.2.0")]
    bodies = {updates._LATEST: latest, updates._API: f"[{','.join(every)}]"}
    u, store, _ = _updates(tmp_path, monkeypatch, "")
    monkeypatch.setattr(updates, "fetch", lambda url, parse, headers, port=0: parse(bodies[url], None))
    for debug, version in ((False, "0.2.0"), (True, "0.10.0")):
        store.settings.debug = debug
        u.check()
        assert u.state == updates.AVAILABLE and u.release.version == version
        assert u.release.msi.endswith(f"/XrayHub-{version}-ru-RU.msi")
    bodies[updates._API] = "[]"
    u.check()
    assert u.state == updates.LATEST and u.release is None


def test_check_failed(tmp_path, monkeypatch):
    u, store, _ = _updates(tmp_path, monkeypatch, "not json")
    u.check()
    assert u.state == updates.FAILED and u.error and not store.update_checked and u.due()


@pytest.mark.parametrize("status, state", [(404, updates.LATEST), (403, updates.FAILED)])
def test_check_status(tmp_path, monkeypatch, status, state):
    """releases/latest: 404 — релизов нет, установлена последняя; другой код — ошибка."""
    u, store, _ = _updates(tmp_path, monkeypatch, "")

    def fail(*args, **kwargs):
        raise fetch.HttpStatus(status, "x")

    monkeypatch.setattr(updates, "fetch", fail)
    u.check()
    assert u.state == state and u.release is None and bool(store.update_checked) == (state == updates.LATEST)


def test_download(tmp_path, monkeypatch):
    """Файл совпал с digest — READY и команда msiexec; не совпал — FAILED, файл удалён, релиз забыт."""
    src = tmp_path / "XrayHub-0.2.0-ru-RU.msi"
    src.write_bytes(b"msi" * 50000)
    u, _, events = _updates(tmp_path, monkeypatch, "")
    good = hashlib.sha256(src.read_bytes()).hexdigest()
    u.release = updates._Release("0.2.0", "page", src.as_uri(), good)
    u.state = updates.AVAILABLE
    u.download()
    assert u.state == updates.READY and ("update", False) in events
    cmd = u.install_command()
    assert cmd.startswith("cmd /d /c start \"\" /wait msiexec /i ") and " /qb-! /norestart AUTOSTART=1 & " in cmd
    assert f'"{tmp_path / "dl" / src.name}"' in cmd and cmd.count(f'start "" "{sys.executable}"') == 2
    assert (tmp_path / "dl" / src.name).read_bytes() == src.read_bytes()
    u.release, u.state = updates._Release("0.2.0", "page", src.as_uri(), "0" * 64), updates.AVAILABLE
    u.download()
    assert u.state == updates.FAILED and not (tmp_path / "dl" / src.name).exists() and not u.install_command()
    assert u.release is None                      # повтор — с новой проверки: у файла другой digest


def test_download_latest(tmp_path, monkeypatch):
    """После найденной версии вышла новее — скачивается она; у неё нет MSI — страница релиза; релиз отозван —
    LATEST; проверка не удалась — скачивается найденная."""
    found = updates._Release("0.2.0", "page", "https://x/XrayHub-0.2.0-ru-RU.msi", "XrayHub-0.2.0-ru-RU.msi")
    loaded = []

    def load(url, path, on_progress, headers, **kw):
        loaded.append(path.name)
        path.write_bytes(b"msi")
        return path.name   # _answer: digest — имя файла

    monkeypatch.setattr(updates, "download", load)
    for body, state, version, files in (
            (_answer("0.3.0", "XrayHub-0.3.0-ru-RU.msi"), updates.READY, "0.3.0", ["XrayHub-0.3.0-ru-RU.msi"]),
            (_answer("0.3.0"), updates.AVAILABLE, "0.3.0", []),
            (_answer("0.1.0", "XrayHub-0.1.0-ru-RU.msi"), updates.LATEST, None, []),
            ("not json", updates.READY, "0.2.0", ["XrayHub-0.2.0-ru-RU.msi"])):
        loaded.clear()
        u, _, events = _updates(tmp_path, monkeypatch, body)
        u.release, u.state = found, updates.AVAILABLE
        u.download()
        assert (u.state, u.release and u.release.version, loaded) == (state, version, files)
        assert any(e[0] == "log" for e in events) == (body == "not json")


def test_cancel(tmp_path, monkeypatch):
    """Отмена при загрузке — сразу AVAILABLE, другие пути не пробуются, файл удалён; скачанное уже не отменить."""
    release = updates._Release("0.2.0", "page", "https://x/a.msi", hashlib.sha256(b"msi").hexdigest())
    u, _, _ = _updates(tmp_path, monkeypatch, "", port=1, block=lambda: u.cancel())
    u.release, u.state = release, updates.AVAILABLE
    calls = []

    def load(url, path, on_progress, headers, cancel_at="", **kw):
        calls.append(kw)
        path.write_bytes(b"msi")
        if cancel_at:
            u.cancel()
            assert u.state == updates.AVAILABLE
        if cancel_at == "progress":
            on_progress(1, 3)
        if cancel_at == "error":
            raise OSError("timeout")
        return release.sha256

    for cancel_at in ("progress", "end", "error"):
        calls.clear()
        monkeypatch.setattr(updates, "download", lambda *a, **kw: load(*a, cancel_at=cancel_at, **kw))
        u.download()
        assert u.state == updates.AVAILABLE and not u.install_command() and not (tmp_path / "dl").exists()
        assert cancel_at == "error" or len(calls) == 1
    monkeypatch.setattr(updates, "download", load)
    u.download()
    assert u.state == updates.READY and u.install_command()


def test_download_blocks_network(tmp_path, monkeypatch):
    """sing-box работает — MSI ставит консоль обновления; сеть не заблокировать — только с согласия, без консоли."""
    src = tmp_path / "XrayHub-0.2.0-ru-RU.msi"
    src.write_bytes(b"msi")
    release = updates._Release("0.2.0", "page", src.as_uri(), hashlib.sha256(b"msi").hexdigest())
    u, _, _ = _updates(tmp_path, monkeypatch, "", block=lambda: Guard(5, "t", "copy.exe"))
    u.release, u.state = release, updates.AVAILABLE
    u.download()
    assert u.state == updates.READY and u.install_command().startswith("copy.exe --update-console ")

    def fail():
        raise OSError("0x5")

    u, _, events = _updates(tmp_path, monkeypatch, "", block=fail)
    u.release, u.state = release, updates.AVAILABLE
    u.download()
    assert u.state == updates.UNGUARDED and "0x5" in u.error and not u.install_command() and not u.due()
    assert ("log", T.app.log_error + u.error) in events
    u.install_unguarded()
    assert u.state == updates.READY and u.install_command().startswith("cmd ")


def test_any_way(tmp_path, monkeypatch):
    """Напрямую не прошло — порт работающей группы и строка «Лога»; ответ с кодом — без повтора."""
    monkeypatch.setattr(fetch, "_system_proxy", lambda url: False)
    u, _, events = _updates(tmp_path, monkeypatch, "", port=1080)
    calls = []

    def call(url, proxy=True, port=0):
        calls.append(port)
        if not port:
            raise OSError("refused")
        return url

    assert u._any_way(call, "x") == "x" and calls == [0, 1080] and events[-1][0] == "log"
    assert T.fetch.via_group in events[-1][1]

    def status(url, proxy=True, port=0):
        raise fetch.HttpStatus(404, "Not Found")

    events.clear()
    with pytest.raises(fetch.HttpStatus):
        u._any_way(status, "x")
    assert not events

