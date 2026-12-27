"""Значок в области уведомлений Windows (Shell_NotifyIconW) через ctypes. pystray не подходит: ему нужен Pillow,
а меню он собирает заранее, а не при открытии."""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes as w

from .texts import T

if sys.platform == "win32":
    _LRESULT = ctypes.c_ssize_t
    _WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class _WndClass(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("lpfnWndProc", _WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                    ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                    ("lpszClassName", w.LPCWSTR)]

    class _NotifyIconData(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                    ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                    ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                    ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                    ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", w.HICON)]

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _u32.DefWindowProcW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _u32.DefWindowProcW.restype = _LRESULT
    _u32.RegisterClassW.argtypes = (ctypes.POINTER(_WndClass),)
    _u32.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
    _u32.CreateWindowExW.restype = w.HWND
    _u32.FindWindowW.argtypes = (w.LPCWSTR, w.LPCWSTR)
    _u32.FindWindowW.restype = w.HWND
    _u32.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    _u32.AllowSetForegroundWindow.argtypes = (w.DWORD,)
    _u32.DestroyWindow.argtypes = (w.HWND,)
    _u32.ChangeWindowMessageFilterEx.argtypes = (w.HWND, w.UINT, w.DWORD, w.LPVOID)
    _u32.RegisterWindowMessageW.argtypes = (w.LPCWSTR,)
    _u32.RegisterWindowMessageW.restype = w.UINT
    _u32.PostMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _u32.GetMessageW.argtypes = (ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
    _u32.TranslateMessage.argtypes = (ctypes.POINTER(w.MSG),)
    _u32.DispatchMessageW.argtypes = (ctypes.POINTER(w.MSG),)
    _u32.LoadImageW.argtypes = (w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
    _u32.LoadImageW.restype = w.HANDLE
    _u32.LoadIconW.argtypes = (w.HINSTANCE, w.LPVOID)
    _u32.LoadIconW.restype = w.HICON
    _u32.GetSystemMetrics.argtypes = (ctypes.c_int,)
    _u32.CreatePopupMenu.restype = w.HMENU
    _u32.AppendMenuW.argtypes = (w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR)
    _u32.TrackPopupMenu.argtypes = (w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID)
    _u32.DestroyMenu.argtypes = (w.HMENU,)
    _u32.GetCursorPos.argtypes = (ctypes.POINTER(w.POINT),)
    _u32.SetForegroundWindow.argtypes = (w.HWND,)
    _shell32 = ctypes.WinDLL("shell32")
    _shell32.Shell_NotifyIconW.argtypes = (w.DWORD, ctypes.POINTER(_NotifyIconData))
    _k32 = ctypes.WinDLL("kernel32")
    _k32.GetModuleHandleW.argtypes = (w.LPCWSTR,)
    _k32.GetModuleHandleW.restype = w.HMODULE

_WM_APP_TRAY, _WM_DESTROY, _WM_CLOSE = 0x8001, 0x0002, 0x0010
_WM_LBUTTONUP, _WM_LBUTTONDBLCLK, _WM_RBUTTONUP, _WM_CONTEXTMENU = 0x0202, 0x0203, 0x0205, 0x007B
_NIM_ADD, _NIM_MODIFY, _NIM_DELETE = 0, 1, 2
_MF_GRAYED, _MF_CHECKED, _MF_POPUP, _MF_SEPARATOR = 0x1, 0x8, 0x10, 0x800
_CLASS = "XrayHubTray"
_TITLE, _TITLE_COPY = "XrayHub", "XrayHub copy"  # имя окна трея: по нему running и show_running отличают программу от копий


def running() -> bool:
    """Есть окно трея запущенной программы (не копии)."""
    return sys.platform == "win32" and bool(_u32.FindWindowW(_CLASS, _TITLE))


def show_running(timeout: float = 5) -> bool:
    """Показать окно уже запущенной программы — как щелчком по её значку в трее. Значка ещё нет (она запускается) —
    ждать до timeout (с). False — значок не найден или сообщение не принято; не Windows."""
    if sys.platform != "win32":
        return False
    end = time.monotonic() + timeout
    while not (hwnd := _u32.FindWindowW(_CLASS, _TITLE)):
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    pid = w.DWORD()
    _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    _u32.AllowSetForegroundWindow(pid.value)  # иначе Windows не даст фоновому процессу вывести окно вперёд
    return bool(_u32.PostMessageW(hwnd, _WM_APP_TRAY, 0, _WM_LBUTTONUP))


def _build(items: list, actions: dict[int, object]) -> int:
    """HMENU из пунктов; действия — по номерам команд в actions. Подменю удаляются вместе с меню."""
    menu = _u32.CreatePopupMenu()
    for item in items:
        if item is None:
            _u32.AppendMenuW(menu, _MF_SEPARATOR, 0, None)
            continue
        text, action, *mark = item
        if isinstance(action, list):
            _u32.AppendMenuW(menu, _MF_POPUP, _build(action, actions), text)
            continue
        cid = len(actions) + 1
        actions[cid] = action
        flags = (_MF_CHECKED if mark and mark[0] else 0) | (_MF_GRAYED if action is None else 0)
        _u32.AppendMenuW(menu, flags, cid, text)
    return menu


class Tray:
    """Значок со своим окном и циклом сообщений в отдельном потоке. menu() собирает пункты при каждом открытии,
    в потоке трея: (текст, действие), (текст, действие, отмечен), (текст, [пункты]) — подменю, (текст, None) —
    неактивный, None — разделитель; «\t» в тексте отделяет подпись справа. on_action(действие) вызывается
    из потока трея, клик по значку — on_action("show"). copy — копия программы: show_running её не находит."""

    def __init__(self, tooltip: str, menu: Callable[[], list], on_action: Callable[[object], None],
                 icon_path: str | None = None, copy: bool = False) -> None:
        if sys.platform != "win32":
            raise OSError(T.tray.unsupported)
        self._tooltip, self._menu, self._on_action, self._icon_path = tooltip, menu, on_action, icon_path
        self._title = _TITLE_COPY if copy else _TITLE
        self._ready = threading.Event()
        self._hwnd = None
        threading.Thread(target=self._run, name="tray", daemon=True).start()
        if not self._ready.wait(5) or not self._hwnd:
            raise OSError(T.tray.create_failed)

    def set_tooltip(self, text: str) -> None:
        self._nid.szTip = text[:127]
        _shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(self._nid))

    def close(self) -> None:
        if self._hwnd:
            _u32.PostMessageW(self._hwnd, _WM_CLOSE, 0, 0)
            self._hwnd = None

    def _run(self) -> None:
        self._wndproc = _WNDPROC(self._on_message)  # ссылка обязательна: иначе GC соберёт колбэк
        hinst = _k32.GetModuleHandleW(None)
        _u32.RegisterClassW(ctypes.byref(_WndClass(lpfnWndProc=self._wndproc, hInstance=hinst,
                                                   lpszClassName=_CLASS)))
        self._taskbar_created = _u32.RegisterWindowMessageW("TaskbarCreated")  # до окна: его ждёт _on_message
        # окно верхнего уровня, не message-only: TaskbarCreated рассылается только таким
        self._hwnd = _u32.CreateWindowExW(0, _CLASS, self._title, 0, 0, 0, 0, 0, None, None, hinst, None)
        if not self._hwnd:
            self._ready.set()
            return
        # с правами администратора сообщения от Проводника и show_running (без прав) иначе не доходят
        for msg_id in (self._taskbar_created, _WM_APP_TRAY):
            _u32.ChangeWindowMessageFilterEx(self._hwnd, msg_id, 1, None)  # MSGFLT_ALLOW

        hicon = None
        if self._icon_path:
            size = _u32.GetSystemMetrics(49) or 16  # SM_CXSMICON: 16 при 100 %, больше при масштабе экрана
            hicon = _u32.LoadImageW(None, self._icon_path, 1, size, size, 0x0010)  # IMAGE_ICON, LR_LOADFROMFILE
        self._nid = _NotifyIconData(cbSize=ctypes.sizeof(_NotifyIconData), hWnd=self._hwnd, uID=1,
                                    uFlags=1 | 2 | 4,  # NIF_MESSAGE | NIF_ICON | NIF_TIP
                                    uCallbackMessage=_WM_APP_TRAY, szTip=self._tooltip[:127],
                                    hIcon=hicon or _u32.LoadIconW(None, ctypes.c_void_p(32512)))  # IDI_APPLICATION
        _shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(self._nid))
        self._ready.set()

        msg = w.MSG()
        while _u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _u32.TranslateMessage(ctypes.byref(msg))
            _u32.DispatchMessageW(ctypes.byref(msg))

    def _on_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == _WM_APP_TRAY:
            ev = lparam & 0xFFFF
            if ev in (_WM_LBUTTONUP, _WM_LBUTTONDBLCLK):
                self._on_action("show")
            elif ev in (_WM_RBUTTONUP, _WM_CONTEXTMENU):
                self._show_menu(hwnd)
        elif msg == self._taskbar_created:  # Проводник перезапустился — значок нужно добавить заново
            _shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(self._nid))
        elif msg == _WM_CLOSE:
            _u32.DestroyWindow(hwnd)
        elif msg == _WM_DESTROY:
            _shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(self._nid))
            _u32.PostQuitMessage(0)
        else:
            return _u32.DefWindowProcW(hwnd, msg, wparam, lparam)
        return 0

    def _show_menu(self, hwnd: int) -> None:
        actions: dict[int, object] = {}
        menu = _build(self._menu(), actions)
        pt = w.POINT()
        _u32.GetCursorPos(ctypes.byref(pt))
        _u32.SetForegroundWindow(hwnd)
        # TPM_RETURNCMD | TPM_NONOTIFY | TPM_BOTTOMALIGN
        cmd = _u32.TrackPopupMenu(menu, 0x0100 | 0x0080 | 0x0020, pt.x, pt.y, 0, hwnd, None)
        _u32.PostMessageW(hwnd, 0, 0, 0)  # WM_NULL — иначе меню не закрывается по клику мимо
        _u32.DestroyMenu(menu)
        if actions.get(cmd) is not None:
            self._on_action(actions[cmd])
