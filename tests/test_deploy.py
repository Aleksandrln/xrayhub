"""Скрипты deploy/: ядра из архива в кэше (сеть не нужна), страница лицензии мастера MSI."""
from __future__ import annotations

import hashlib
import importlib.util
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from engine import exes
from gui.pages import about
from helpers import ROOT

_DEPLOY = ROOT / "deploy"


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, _DEPLOY / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fetch_cores = _script("fetch_cores")
license_rtf = _script("license_rtf")
sys.modules["license_rtf"] = license_rtf  # pack_msi импортирует его как соседний модуль
pack_msi = _script("pack_msi")


def _core(cache: Path, name: str, members: dict[str, bytes], **extra: object) -> dict:
    """Архив name-1.0.zip в кэше и его запись как в cores.toml."""
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"{name}-1.0.zip"
    with zipfile.ZipFile(path, "w") as z:
        for n, data in members.items():
            z.writestr(n, data)
    return {"version": "1.0", "url": "http://127.0.0.1:9/{version}.zip", "license": "MIT",
            "source": "https://example.invalid/v{version}", "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            **extra}


def test_fetch_from_cache(tmp_path):
    cache, dest = tmp_path / "cache", tmp_path / "bin"
    cores = {"xray": _core(cache, "xray", {"xray-1.0/xray.exe": b"exe", "xray-1.0/LICENSE": b"L",
                                           "xray-1.0/extra.dll": b"x"}, files=["xray.exe", "LICENSE"])}
    (dest / "xray").mkdir(parents=True)
    (dest / "xray" / "old.exe").write_bytes(b"old")
    fetch_cores.fetch(cores, dest, cache)
    assert sorted(p.name for p in (dest / "xray").iterdir()) == ["LICENSE", "xray.exe"]
    notice = (dest / "THIRD-PARTY.txt").read_text("utf-8")
    assert "xray 1.0" in notice and "xray\\LICENSE" in notice and "https://example.invalid/v1.0" in notice
    assert "sb-router" in notice and "sing-box/tree/v1." in notice     # версия — из router/go.mod


def test_missing_file(tmp_path):
    cores = {"xray": _core(tmp_path, "xray", {"xray.exe": b"exe"}, files=["xray.exe", "geoip.dat"])}
    with pytest.raises(ValueError, match="geoip.dat"):
        fetch_cores.fetch(cores, tmp_path / "bin", tmp_path)


def test_bad_hash_downloads_again(tmp_path):
    """Архив в кэше с другим хешем не берётся: скачивание (здесь — недоступный порт) и OSError."""
    cores = {"xray": _core(tmp_path, "xray", {"xray.exe": b"exe"}, files=["xray.exe"])}
    cores["xray"]["sha256"] = "0" * 64
    with pytest.raises(OSError):
        fetch_cores.fetch(cores, tmp_path / "bin", tmp_path)


def test_find_exe_bundled(tmp_path, monkeypatch):
    """bin\\<имя>\\ (ядра сборки) — раньше core\\ и router\\build\\ (при запуске из исходников)."""
    monkeypatch.setattr(exes, "_DIR", tmp_path)
    monkeypatch.setattr(exes.shutil, "which", lambda exe: None)
    for folder in (("router", "build"), ("core",), ("bin", exes.ROUTER)):
        exe = tmp_path.joinpath(*folder, exes.exe_name(exes.ROUTER))
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        assert exes.find_exe(exes.ROUTER) == str(exe)


def test_untested_version():
    """Проверенные версии — из deploy/config/cores.toml; другая — предупреждение с обеими версиями."""
    cores = tomllib.loads((_DEPLOY / "config" / "cores.toml").read_text("utf-8"))
    xray = cores["xray"]["version"]
    assert exes._tested("xray") == xray and exes._tested("nope") == ""
    assert exes.untested("xray", f"Xray {xray} (Xray, Penetrates Everything.) abc (go1.25 windows/amd64)") == ""
    note = exes.untested("xray", "Xray 1.13.0 (Xray, Penetrates Everything.)")
    assert "1.13.0" in note and xray in note
    assert exes.number("sb-router, sing-box v1.14.2") == "1.14.2"
    assert exes.number("strange") == "strange"


def test_outdated_xray(monkeypatch):
    """xray старее base.version.min шаблона — ошибка с обеими версиями; ядро сборки не старее."""
    def check(version):
        monkeypatch.setattr(exes, "_check", lambda *a: (True, f"Xray {version} (Xray, Penetrates Everything.)"))
        return exes.check_xray("xray")
    low = exes.min_version()
    ok, error = check("26.9.30")   # по числам, а не как строки
    assert not ok and "26.9.30" in error and low in error
    assert check(low)[0] and check("27.1")[0] and check(exes._tested("xray"))[0]
    assert check("dev")[0]         # без номера: решает сам xray при запуске


def test_usable_xray(monkeypatch):
    """Свой xray старее нужного — запускается встроенный, с причиной; остальные случаи — путь из настроек."""
    tested = exes._tested("xray")
    versions = {"own": tested, "old": "26.9.30", "new": "99.1"}
    monkeypatch.setattr(exes, "find_exe", lambda name: "own")
    monkeypatch.setattr(exes, "_check", lambda path, *a: (path in versions, f"Xray {versions.get(path)} (Xray)"))
    exe, problem = exes.usable_xray("old")
    assert exe == "own" and "26.9.30" in problem and exes.min_version() in problem
    assert [exes.usable_xray(p) for p in ("own", "new", "нет")] == [("own", ""), ("new", ""), ("нет", "")]
    versions["own"] = "26.1.1"     # встроенный тоже не подходит: ошибку покажет запуск
    assert exes.usable_xray("old") == ("old", "")


@pytest.mark.parametrize("culture", ["ru-RU", "en-US"])
def test_license_rtf(culture):
    """Вступление из .wxl, абзацы GPL — одной строкой, заголовки жирным, только ASCII."""
    text = license_rtf.rtf(license_rtf.notice(culture), (ROOT / "LICENSE").read_text("utf-8"))
    assert text.isascii() and text.startswith("{\\rtf1") and text.rstrip().endswith("}")
    assert "AleksandrLn" in text and "bin\\\\THIRD-PARTY.txt" in text
    assert about._SOURCE_URL in license_rtf.notice(culture)  # ссылка мастера = ссылка «О программе»
    assert "\\b 0. Definitions.\\par" in text and "\\b0 The GNU General Public License is a free, copyleft" in text


def test_pack_msi_commands_do_not_share_files():
    """wix build культур идут параллельно: выход и промежуточный каталог у каждой свои."""
    def paths(culture):
        cmd = pack_msi._command("1.2.3", culture)
        return cmd[cmd.index("-o") + 1], cmd[cmd.index("-intermediateFolder") + 1]
    ru, en = paths("ru-RU"), paths("en-US")
    assert ru[0].endswith("XrayHub-1.2.3-ru-RU.msi") and not set(ru) & set(en)


def test_license_rtf_write(tmp_path):
    out = tmp_path / "sub" / "License-en-US.rtf"
    license_rtf.write("en-US", out)
    assert out.read_text("ascii").startswith("{\\rtf1")


def test_autostart_command(monkeypatch):
    """Автозапуск — тот же exe (в сборке) или run.pyw под pythonw, свёрнутым в трей; пути с пробелами — в кавычках."""
    from common import autostart
    from common.runtime import helper
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Users\A B\Programs\XrayHub\XrayHub.exe")
    assert autostart.command() == r'"C:\Users\A B\Programs\XrayHub\XrayHub.exe" --minimized'
    monkeypatch.setattr(sys, "frozen", False)
    assert helper.program_argv(["x"])[1:] == [str(helper._PROGRAM), "x"]
