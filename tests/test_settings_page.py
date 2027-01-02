"""gui/pages/settings.py: сохранение, версии ядер, язык."""
import re
from copy import copy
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


class _Prefs:
    """Глобал Slint: структура записывается и как dict, читается — копией."""

    def __setattr__(self, name: str, value: object) -> None:
        super().__setattr__(name, SimpleNamespace(**value) if isinstance(value, dict) else value)

    def __getattribute__(self, name: str) -> object:
        value = super().__getattribute__(name)
        return copy(value) if isinstance(value, SimpleNamespace) else value


def _edit(prefs: _Prefs, struct: str, **fields) -> None:
    """Правка полей формы: struct — form или port_auth."""
    setattr(prefs, struct, vars(getattr(prefs, struct)) | fields)


def _page(ctrl: SimpleNamespace, background, **window) -> tuple[settings.SettingsPage, _Prefs]:
    """Страница настроек без окна и её Prefs; background — MainWindow.background."""
    win = SimpleNamespace(ui=SimpleNamespace(Prefs=_Prefs()), ctrl=ctrl, bind=lambda *a, **kw: None,
                          background=background, **window)
    return settings.SettingsPage(win), win.ui.Prefs


def test_settings_check_in_background():
    """Сохранение: настройки применяются сразу, `version` ядер — в work (фон), тост и предупреждения — в then."""
    calls, jobs, toasts = [], [], []
    store = SimpleNamespace(settings=Settings())
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new),
                           check_cores=lambda: calls.append(store.settings.xray_path) or _CORES)
    page, prefs = _page(ctrl, lambda work, then: jobs.append((work, then)), toast=lambda *a: toasts.append(a))
    _edit(prefs, "form", xray=" /x/xray.exe ")
    page._on_save()
    assert store.settings.xray_path == "/x/xray.exe" and not calls and not toasts
    [(work, then)] = jobs
    then(work())
    assert calls == ["/x/xray.exe"] and prefs.xray_warning == ""
    then((_XRAY._replace(note="старый"), (False, "нет роутера")))
    assert prefs.xray_warning == "старый" and prefs.router_note == "нет роутера"
    then((XrayPick("/x/xray.exe", "", "сбой"), _CORES[1]))
    assert toasts == [(T.settings.saved, GREEN),
                      (f"{T.settings.saved} · старый · нет роутера", YELLOW), ("сбой", RED)]


def test_empty_xray_path_is_bundled(monkeypatch):
    """Поле пути к xray очищено — в настройках и в поле сразу путь встроенного."""
    monkeypatch.setattr(settings.exes, "find_exe", lambda name: "own")
    store = SimpleNamespace(settings=Settings(xray_path="old"))
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new), check_cores=None)
    page, prefs = _page(ctrl, lambda work, then: None)
    _edit(prefs, "form", xray=" ")
    page._on_save()
    assert store.settings.xray_path == prefs.form.xray == "own"


def test_form_is_saved_state_after_save(monkeypatch):
    """После сохранения форма равна saved (напоминания нет): пробелы убраны, вместо пустого URL — прежний,
    автозапуск не записался — переключатель возвращается, вместо «Сохранено» — тост с ошибкой."""
    def fail(on: bool) -> None:
        raise OSError("реестр")
    monkeypatch.setattr(settings.autostart, "set_enabled", fail)
    store, toasts = SimpleNamespace(settings=Settings(xray_path="x")), []
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new), check_cores=None)
    page, p = _page(ctrl, lambda work, then: None, toast=lambda *a: toasts.append(a))
    before = vars(p.form)
    _edit(p, "form", first_port=" 2000 ", probe_url=" http://a ", ip_url="", lan=True, autostart=True)
    page._on_save()
    assert p.form == p.saved
    assert vars(p.saved) == before | {"first_port": "2000", "probe_url": "http://a", "lan": True}
    assert toasts == [(T.settings.autostart_error.format(error="реестр"), RED)]


def test_picked_xray_in_form():
    """«Обзор…»: выбранный путь — в форме, до «Сохранить» — несохранённый."""
    page, p = _page(SimpleNamespace(store=SimpleNamespace(settings=Settings(xray_path="old"))), None)
    page._on_pick_xray("new")
    assert (p.form.xray, p.saved.xray) == ("new", "old")


def test_all_form_fields_marked():
    """Каждое поле структур формы в разметке сравнивается с сохранённым: без этого у него нет жёлтой рамки."""
    markup = (ROOT / "gui" / "ui" / "pages" / "settings.slint").read_text(encoding="utf-8")
    for struct, form, saved in (("PrefsForm", "form", "saved"), ("PortAuth", "port-auth", "saved-port-auth")):
        fields = re.findall(r"^ +([\w-]+):", re.search(rf"struct {struct} \{{(.*?)\n\}}", markup, re.S)[1], re.M)
        assert fields
        for name in fields:
            assert re.search(rf"<=> Prefs\.{form}\.{name};", markup), name
            assert re.search(rf"(saved:|!=) Prefs\.{saved}\.{name};", markup), name


def test_notify_down_saved():
    """«Уведомлять, если сервер не отвечает»: из настроек в форму и обратно."""
    store = SimpleNamespace(settings=Settings(notify_down=False))
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new), check_cores=None)
    page, prefs = _page(ctrl, lambda work, then: None)
    assert prefs.form.notify_down is False
    _edit(prefs, "form", notify_down=True)
    page._on_save()
    assert store.settings.notify_down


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
    _edit(p, "form", lan=True)
    _edit(p, "port_auth", lock=True, login="me", password="два слова")
    page._on_apply_port_auth()
    assert toasts == [(T.settings.port_auth_error,)] and not p.saved_port_auth.lock and store.settings == Settings()
    _edit(p, "port_auth", password=" secret ")
    page._on_apply_port_auth()
    assert store.settings == Settings(port_login="me", port_password="secret")
    assert p.saved_port_auth == p.port_auth
    _edit(p, "port_auth", lock=False)
    page._on_apply_port_auth()
    assert store.settings == Settings(port_login="me") and not p.saved_port_auth.lock and p.form.lan
