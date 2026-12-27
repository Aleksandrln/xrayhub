"""gui/pages/log.py: уровень строк, фильтр, предел."""
from types import SimpleNamespace

import pytest

from common import texts
from common.texts import T
from gui.kit.theme import RED
from gui.pages import log


def _log_page(monkeypatch):
    monkeypatch.setattr(log.applog, "write", lambda text: None)
    ui = SimpleNamespace(Log=SimpleNamespace(level="all", source="all", search=""))
    copied = []
    page = log.LogPage(SimpleNamespace(ui=ui, bind=lambda *a, **kw: None, later=lambda *a: None,
                                       on_copy=copied.append))
    return page, ui.Log, copied


@pytest.mark.parametrize("text, level", [
    ("[xray] [Info] [87] proxy/vless/inbound: firstLen = 2282", "info"),
    ("[xray :10808] [Warning] [1] core: x", "warning"),
    ("[xray] [Error] x", "error"),
    ("[xray] [Debug] x", "all"),
    ("[xray] from 1.1.1.1 accepted tcp:error.com:443", "info"),
    ("[xray] Failed to start: main: x", "error"),
    ("[sing-box] INFO [23 0ms] router: found process path: C:\\ERROR\\x.exe", "info"),
    ("[sing-box] WARN x", "warning"),
    ("[sing-box] FATAL x", "error"),
])
def test_log_level(text, level):
    assert log._level(text) == log._THRESHOLDS[level]


def test_log_level_of_own_messages(restore_language):
    """Пометка уровня в текстах XrayHub — одна во всех языках."""
    for lang in texts.LANGS:
        texts.use(lang)
        assert log._level(T.app.log_error + "x") == log._level(T.singbox.helper_crash) == log._ERROR
        assert log._level(T.xray.front_failed_log) == log._level(T.xray.server_rejected_log) == log._ERROR
        assert {log._level(t) for t in (T.subs.gone, T.subs.insecure, T.xray.retry, T.singbox.retry)} \
            == {log._WARNING}
        assert log._level(T.app.log_file) == log._level(T.subs.pinned) == log._INFO


def test_log_filter(monkeypatch):
    """Уровень — выбранный и важнее, источник и поиск действуют вместе, строки одного сообщения — тоже; копируются
    показанные строки."""
    page, ui, copied = _log_page(monkeypatch)
    for text in ("[xray] [Info] a.com", "[xray :1080] [Warning] a.com", "[sing-box] ERROR b.com\nподробности",
                 "[xrayhub] c"):
        page.append(text)

    def shown(level="all", source="all", search=""):
        ui.level, ui.source, ui.search = level, source, search
        page._on_filter()
        return [r["text"].split(" ", 1)[-1] for r in page._rows.items]
    warning, error = "[xray :1080] [Warning] a.com", "[sing-box] ERROR b.com"
    assert len(shown()) == 5
    assert shown("warning") == [warning, error, "подробности"]
    assert shown(source="xray", search=" A.COM ") == ["[xray] [Info] a.com", warning]
    assert shown(source="app") == ["[xrayhub] c"]
    assert shown("error", "sing-box") == [error, "подробности"]
    page.append("[sing-box] INFO скрыта")
    page.append("[sing-box] ERROR ещё")
    assert [r["tone"] for r in page._rows.items] == [RED] * 3
    page._on_copy()
    assert copied[0].count("\n") == 2 and "скрыта" not in copied[0]
    page._on_clear()
    assert not page._rows.items and not shown()


def test_log_limit_with_filter(monkeypatch):
    """Предел — отдельно у предупреждений с ошибками и у остальных строк: частые «Info» не вытесняют ошибки, порядок
    строк прежний. Скрытые фильтром старые строки тоже уходят."""
    monkeypatch.setattr(log, "_LOG_LIMIT", 2)
    page, ui, _ = _log_page(monkeypatch)

    def add(marks):
        for mark in marks:
            page.append(f"[sing-box] {mark}")

    def shown():
        return [r["text"].split("] ")[1] for r in page._rows.items]
    add(["INFO 1", "ERROR 2", "INFO 3", "INFO 4", "INFO 5"])
    assert shown() == ["ERROR 2", "INFO 4", "INFO 5"]
    add(["WARN 6", "ERROR 7"])
    assert shown() == ["INFO 4", "INFO 5", "WARN 6", "ERROR 7"]
    ui.level = "error"
    page._on_filter()
    add(["INFO 8", "ERROR 9"])   # уходят скрытые INFO 4 и WARN 6
    assert shown() == ["ERROR 7", "ERROR 9"]
    ui.level = "all"
    page._on_filter()
    assert shown() == ["INFO 5", "ERROR 7", "INFO 8", "ERROR 9"]
    page._on_clear()
    add(["INFO 1", "INFO 2"])
    assert shown() == ["INFO 1", "INFO 2"]
