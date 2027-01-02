"""gui/pages/settings.py: сохранение, версии ядер, язык."""
import re
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.state.models import Settings
from common.texts import T
from engine.exes import XrayPick
from gui.kit.theme import GREEN, RED, YELLOW
from gui.pages import settings
from helpers import ROOT

_XRAY = XrayPick("/x/xray.exe", "1.0", "")
_CORES = _XRAY, (True, "sb-router, sing-box v1.14.2")   # ответ Controller.check_cores: всё в порядке


def _page(ctrl: SimpleNamespace, background, **window) -> tuple[settings.SettingsPage, SimpleNamespace]:
    """Страница настроек без окна и её Prefs; background — MainWindow.background."""
    win = SimpleNamespace(ui=SimpleNamespace(Prefs=SimpleNamespace()), ctrl=ctrl, bind=lambda *a, **kw: None,
                          background=background, **window)
    return settings.SettingsPage(win), win.ui.Prefs


def test_settings_check_in_background():
    """Сохранение: настройки применяются сразу, `version` ядер — в work (фон), тост и предупреждения — в then."""
    calls, jobs, toasts = [], [], []
    store = SimpleNamespace(settings=Settings())
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new),
                           check_cores=lambda: calls.append(store.settings.xray_path) or _CORES)
    page, prefs = _page(ctrl, lambda work, then: jobs.append((work, then)), toast=lambda *a: toasts.append(a))
    prefs.xray = " /x/xray.exe "
    page._on_save()
    assert store.settings.xray_path == "/x/xray.exe" and not calls and not toasts
    [(work, then)] = jobs
    then(work())
    assert calls == ["/x/xray.exe"] and prefs.xray_warning == ""
    then((_XRAY._replace(note="старый"), (False, "нет роутера")))
    assert prefs.xray_warning == "старый" and prefs.router_note == "нет роутера"
    then((XrayPick("/x/xray.exe", "", "сбой"), _CORES[1]))
    assert toasts == [(T.settings.saved.format(version="xray 1.0 · sing-box 1.14.2"), GREEN),
                      (T.settings.saved.format(version="старый · нет роутера"), YELLOW), ("сбой", RED)]


def test_empty_xray_path_is_bundled(monkeypatch):
    """Поле пути к xray очищено — в настройках и в поле сразу путь встроенного."""
    monkeypatch.setattr(settings.exes, "find_exe", lambda name: "own")
    store = SimpleNamespace(settings=Settings(xray_path="old"))
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new), check_cores=None)
    page, prefs = _page(ctrl, lambda work, then: None)
    prefs.xray = " "
    page._on_save()
    assert store.settings.xray_path == prefs.xray == "own"


def test_form_is_saved_state_after_save(monkeypatch):
    """После сохранения форма равна saved (напоминания нет): пробелы убраны, вместо пустого URL — прежний,
    автозапуск не записался — переключатель возвращается, вместо «Сохранено» — тост с ошибкой."""
    def fail(on: bool) -> None:
        raise OSError("реестр")
    monkeypatch.setattr(settings.autostart, "set_enabled", fail)
    store, toasts = SimpleNamespace(settings=Settings(xray_path="x")), []
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new), check_cores=None)
    page, p = _page(ctrl, lambda work, then: None, toast=lambda *a: toasts.append(a))
    p.first_port, p.probe_url, p.ip_url, p.lan, p.autostart = " 2000 ", " http://a ", "", True, True
    page._on_save()
    assert {name: getattr(p, name) for name in p.saved} == p.saved
    assert p.saved | {"first_port": "2000", "probe_url": "http://a", "ip_url": Settings.ip_url, "lan": True,
                      "autostart": False} == p.saved
    assert toasts == [(T.settings.autostart_error.format(error="реестр"), RED)]


def test_all_form_fields_in_changed():
    """Каждое поле формы (in-out у Prefs) участвует в Prefs.changed — иначе о его правке не напомнят — и в разметке
    сравнивается с сохранённым: changed у поля — жёлтая рамка."""
    markup = (ROOT / "gui" / "ui" / "pages.slint").read_text(encoding="utf-8")
    prefs = re.search(r"export global Prefs \{(.*?)\n\}", markup, re.S)[1]
    fields = set(re.findall(r"in-out property <[^>]+> ([\w-]+)", prefs))
    compared = {name for prop in ("changed", "port-auth-changed")
                for name in re.findall(r"[\w.-]+", re.search(rf"out property <bool> {prop}:(.*?);", prefs, re.S)[1])}
    marked = set(re.findall(r"changed: Prefs\.([\w-]+) != \(?Prefs\.saved", markup))
    assert fields and not fields - compared and not fields - marked


def test_settings_cores_on_open():
    """Страница открыта: версия sing-box («…» — до ответа) и предупреждение под путём к xray, без тоста."""
    ctrl = SimpleNamespace(store=SimpleNamespace(settings=Settings()),
                           check_cores=lambda: (_XRAY._replace(note="старый"), _CORES[1]))
    page, prefs = _page(ctrl, lambda work, then: then(work()))
    assert prefs.router_note == T.settings.router_note.format(version="…")
    page.check_cores()
    assert prefs.router_note == T.settings.router_note.format(version="1.14.2") and prefs.xray_warning == "старый"


@pytest.mark.parametrize("button", ["_on_apply_language", "_on_save"])
def test_language_applied_at_once(restore_language, button):
    """Галочка у «Язык» и «Сохранить»: язык сохраняется, тексты, окно и причины сбоя ядер (sync) — сразу на нём;
    ядра проверяются один раз."""
    store = SimpleNamespace(settings=Settings(language="ru"))
    redraws, checks = [], []
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new),
                           set_language=lambda lang: setattr(store, "settings", replace(store.settings, language=lang)),
                           sync=lambda: redraws.append("sync"), check_cores=None)
    page, p = _page(ctrl, lambda work, then: checks.append(work),
                    retranslate=lambda: redraws.append(T.settings.language))
    getattr(page, button)()
    assert not redraws                                         # язык не менялся
    p.language = page._langs.index("en")
    checks.clear()
    getattr(page, button)()
    assert len(checks) == 1
    assert store.settings.language == "en" and p.saved_language == p.language and redraws == ["Language", "sync"]
    assert p.languages.row_data(0).startswith("System default")


def test_port_auth_applied_alone():
    """Галочка у пароля портов: сохраняется только он, недопустимый — тост."""
    store, toasts = SimpleNamespace(settings=Settings()), []
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new))
    page, p = _page(ctrl, None, toast=lambda *a: toasts.append(a))
    p.lan = p.port_lock = True
    p.port_login, p.port_password = "me", "два слова"
    page._on_apply_port_auth()
    assert toasts == [(T.settings.port_auth_error,)] and not p.saved_port_password and store.settings == Settings()
    p.port_password = " secret "
    page._on_apply_port_auth()
    assert store.settings == Settings(port_login="me", port_password="secret")
    assert (p.saved_port_login, p.saved_port_password) == (p.port_login, p.port_password)
    p.port_lock = False
    page._on_apply_port_auth()
    assert store.settings == Settings(port_login="me") and not p.saved_port_password and p.lan
