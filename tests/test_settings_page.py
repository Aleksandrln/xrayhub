"""gui/pages/settings.py: сохранение, версии ядер, язык."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.state.models import Settings
from common.texts import T
from gui.kit.theme import GREEN, YELLOW
from gui.pages import settings

_VERSIONS = "xray 1.0"   # строка версий из заглушки Controller.check_cores


def _page(ctrl: SimpleNamespace, background, **window) -> tuple[settings.SettingsPage, SimpleNamespace]:
    """Страница настроек без окна и её Prefs; background — MainWindow.background."""
    win = SimpleNamespace(ui=SimpleNamespace(Prefs=SimpleNamespace()), ctrl=ctrl, bind=lambda *a, **kw: None,
                          background=background, **window)
    return settings.SettingsPage(win), win.ui.Prefs


def test_settings_check_in_background():
    """Сохранение: настройки применяются сразу, `xray version` — в work (фон), тост — в then."""
    calls, jobs, toasts = [], [], []
    store = SimpleNamespace(settings=Settings())
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new),
                           check_cores=lambda: calls.append(store.settings.xray_path) or (True, _VERSIONS, ""))
    page, prefs = _page(ctrl, lambda work, then: jobs.append((work, then)), toast=lambda *a: toasts.append(a))
    prefs.xray = " /x/xray.exe "
    page._on_save()
    assert store.settings.xray_path == "/x/xray.exe" and not calls and not toasts
    work, then = jobs.pop()
    then(work())
    assert calls == ["/x/xray.exe"] and toasts == [(T.settings.saved.format(version=_VERSIONS), GREEN)]
    then((True, _VERSIONS, "warn"))
    assert toasts[-1] == (T.settings.saved.format(version="warn"), YELLOW)


def test_settings_router_version(monkeypatch):
    """Подсказка «sing-box»: версия роутера — в фоне при открытии страницы; ошибка — её текст и новая попытка при
    следующем открытии, узнанная версия — без повторного запуска."""
    answers = [(False, "не запускается"), (True, "sb-router, sing-box v1.14.2")]
    monkeypatch.setattr(settings.exes, "check_router", lambda path: answers.pop(0))
    ctrl = SimpleNamespace(store=SimpleNamespace(settings=Settings()), tun=SimpleNamespace(exe="/x/sb-router"))
    page, prefs = _page(ctrl, lambda work, then: then(work()))
    assert len(answers) == 2 and prefs.router_note == T.settings.router_note.format(version="…")
    page.check_router()
    assert prefs.router_note == "не запускается"
    page.check_router()
    page.check_router()
    assert not answers and prefs.router_note == T.settings.router_note.format(version="1.14.2")


@pytest.mark.parametrize("button", ["_on_apply_language", "_on_save"])
def test_language_applied_at_once(restore_language, button):
    """Галочка у «Язык» и «Сохранить»: язык сохраняется, тексты, окно и причины сбоя ядер (sync) — сразу на нём."""
    store = SimpleNamespace(settings=Settings(language="ru"))
    redraws = []
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new),
                           set_language=lambda lang: setattr(store, "settings", replace(store.settings, language=lang)),
                           sync=lambda: redraws.append("sync"), check_cores=None)
    page, p = _page(ctrl, lambda work, then: None, retranslate=lambda: redraws.append(T.settings.language))
    getattr(page, button)()
    assert not redraws                                         # язык не менялся
    p.language = page._langs.index("en")
    getattr(page, button)()
    assert store.settings.language == "en" and p.saved_language == p.language and redraws == ["Language", "sync"]
    assert p.languages.row_data(0).startswith("System default")


def test_port_auth_applied_alone():
    """Галочка у пароля портов: сохраняется только он, недопустимый — тост; крестик возвращает сохранённое."""
    store, toasts = SimpleNamespace(settings=Settings()), []
    ctrl = SimpleNamespace(store=store, update_settings=lambda new: setattr(store, "settings", new))
    page, p = _page(ctrl, None, toast=lambda *a: toasts.append(a))
    p.port_lock = p.lan = True
    page._on_port_lock()
    page._on_cancel_port_auth()
    assert not p.port_lock and not p.port_password and store.settings == Settings()
    p.port_lock, p.port_login, p.port_password = True, "me", "два слова"
    page._on_apply_port_auth()
    assert toasts == [(T.settings.port_auth_error,)] and not p.saved_port_lock and store.settings == Settings()
    p.port_password = " secret "
    page._on_apply_port_auth()
    assert store.settings == Settings(port_login="me", port_password="secret")
    assert p.saved_port_lock and (p.saved_port_login, p.saved_port_password) == (p.port_login, p.port_password)
    p.port_lock = False
    page._on_apply_port_auth()
    assert store.settings == Settings(port_login="me") and not p.saved_port_lock and p.lan
