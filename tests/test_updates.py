"""Обновление программы: ответ releases/latest, проверка, скачивание со сверкой SHA-256 (file:// вместо сети)."""
from __future__ import annotations

import hashlib
import json

from app.services import updates
from app.state.store import Store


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


def _updates(tmp_path, monkeypatch, body: str, culture: str = "ru-RU"):
    events = []
    store = Store(tmp_path)
    u = updates.Updates(store, lambda kind, *args: events.append((kind, *args)))
    u.version = "0.1.0"
    monkeypatch.setattr(u._pool, "submit", lambda fn, *args: fn(*args))
    monkeypatch.setattr(u, "_culture", lambda: culture)
    monkeypatch.setattr(updates, "fetch", lambda url, parse, headers: parse(body, None))
    monkeypatch.setattr(updates, "_DOWNLOADS", tmp_path / "dl")
    return u, store, events


def test_check(tmp_path, monkeypatch):
    """Новее — AVAILABLE, время проверки в state.json; та же — LATEST; due — раз в сутки и не при найденной."""
    u, store, events = _updates(tmp_path, monkeypatch, _answer("0.1.0"))
    assert u.due()
    u.check(auto=True)
    assert u.state == updates.LATEST and u.release is None and events[-1] == ("update", True)
    assert store.update_checked and not u.due()
    saved = Store(tmp_path)
    saved.load()
    assert saved.update_checked == store.update_checked
    u, store, _ = _updates(tmp_path, monkeypatch, _answer("0.2.0", "XrayHub-0.2.0-ru-RU.msi"))
    u.check()
    assert u.state == updates.AVAILABLE and u.release.version == "0.2.0"
    store.update_checked = 0
    assert not u.due()


def test_check_failed(tmp_path, monkeypatch):
    u, store, _ = _updates(tmp_path, monkeypatch, "not json")
    u.check()
    assert u.state == updates.FAILED and u.error and not store.update_checked and u.due()


def test_download(tmp_path, monkeypatch):
    """Файл совпал с digest — READY и команда msiexec; не совпал — FAILED, файл удалён."""
    src = tmp_path / "XrayHub-0.2.0-ru-RU.msi"
    src.write_bytes(b"msi" * 50000)
    u, _, events = _updates(tmp_path, monkeypatch, "")
    good = hashlib.sha256(src.read_bytes()).hexdigest()
    u.release = updates._Release("0.2.0", "page", src.as_uri(), good)
    u.state = updates.AVAILABLE
    u.download()
    assert u.state == updates.READY and ("update", False) in events
    cmd = u.install_command()
    assert cmd[:2] == ["msiexec", "/i"] and cmd[-1] == "AUTOSTART=1"
    assert (tmp_path / "dl" / src.name).read_bytes() == src.read_bytes()
    u.release, u.state = updates._Release("0.2.0", "page", src.as_uri(), "0" * 64), updates.AVAILABLE
    u.download()
    assert u.state == updates.FAILED and not (tmp_path / "dl" / src.name).exists() and not u.install_command()
