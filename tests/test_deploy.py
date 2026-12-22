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

_DEPLOY = Path(__file__).parent.parent / "deploy"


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
    cores = {"sing-box": _core(cache, "sing-box", {"sing-box-1.0/sing-box.exe": b"exe", "sing-box-1.0/LICENSE": b"L",
                                                   "sing-box-1.0/extra.dll": b"x"},
                               files=["sing-box.exe", "LICENSE"], licenses={"GPL-3.0.txt": "LICENSE"})}
    (dest / "sing-box").mkdir(parents=True)
    (dest / "sing-box" / "old.exe").write_bytes(b"old")
    fetch_cores.fetch(cores, dest, cache)
    assert sorted(p.name for p in (dest / "sing-box").iterdir()) == ["GPL-3.0.txt", "LICENSE", "sing-box.exe"]
    notice = (dest / "THIRD-PARTY.txt").read_text("utf-8")
    assert "sing-box 1.0" in notice and "sing-box\\LICENSE, sing-box\\GPL-3.0.txt" in notice
    assert "https://example.invalid/v1.0" in notice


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
    """bin\\<имя>\\ (ядра сборки) — раньше core\\ (ядра при запуске из исходников)."""
    monkeypatch.setattr(exes, "_DIR", tmp_path)
    monkeypatch.setattr(exes.shutil, "which", lambda exe: None)
    own = tmp_path / "core" / exes.exe_name("sing-box")
    own.parent.mkdir()
    own.write_bytes(b"")
    assert exes.find_exe("sing-box") == str(own)
    bundled = tmp_path / "bin" / "sing-box" / exes.exe_name("sing-box")
    bundled.parent.mkdir(parents=True)
    bundled.write_bytes(b"")
    assert exes.find_exe("sing-box") == str(bundled)
    assert exes.find_exe("sing-box", str(tmp_path / "core" / "xray")) == str(own)  # рядом с выбранным xray


def test_untested_version():
    """Проверенные версии — из deploy/config/cores.toml; другая — предупреждение с обеими версиями."""
    cores = tomllib.loads((_DEPLOY / "config" / "cores.toml").read_text("utf-8"))
    xray, singbox = cores["xray"]["version"], cores["sing-box"]["version"]
    assert exes._tested("xray") == xray and exes._tested("nope") == ""
    assert exes.untested("xray", f"Xray {xray} (Xray, Penetrates Everything.) abc (go1.25 windows/amd64)") == ""
    assert exes.untested("sing-box", f"sing-box version {singbox}") == ""
    note = exes.untested("sing-box", "sing-box version 1.13.0")
    assert "1.13.0" in note and singbox in note
    assert exes.number("strange") == "strange"


@pytest.mark.parametrize("culture", ["ru-RU", "en-US"])
def test_license_rtf(culture):
    """Вступление из .wxl, абзацы GPL — одной строкой, заголовки жирным, только ASCII."""
    text = license_rtf.rtf(license_rtf.notice(culture), (_DEPLOY.parent / "LICENSE").read_text("utf-8"))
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
