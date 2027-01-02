"""Окно-уведомление Windows в углу экрана: поверх других программ, без кнопки в панели задач и не забирая ввод у
программы, с которой работает пользователь. Рисует его Slint, здесь — место и поведение: Slint для Python их не
задаёт. На других ОС — заглушки."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as w

IS_WINDOWS = sys.platform == "win32"
ROUNDED = IS_WINDOWS and sys.getwindowsversion().build >= 22000  # Windows 11: скругляет окно и рисует его рамку
_MARGIN = 12   # отступ от края экрана и панели задач, логические пиксели
_EDGE = 0x4e4843  # Theme.edge (#43484e) как COLORREF

if IS_WINDOWS:
    class _Sent(ctypes.Structure):
        """CWPSTRUCT."""
        _fields_ = [("lParam", w.LPARAM), ("wParam", w.WPARAM), ("message", w.UINT), ("hwnd", w.HWND)]

    class _WindowPos(ctypes.Structure):
        """WINDOWPOS."""
        _fields_ = [("hwnd", w.HWND), ("after", w.HWND), ("x", ctypes.c_int), ("y", ctypes.c_int),
                    ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", w.UINT)]

    _HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)
    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _u32.SetWindowsHookExW.restype = w.HHOOK
    _u32.SetWindowsHookExW.argtypes = (ctypes.c_int, _HOOKPROC, w.HINSTANCE, w.DWORD)
    _u32.UnhookWindowsHookEx.argtypes = (w.HHOOK,)
    _u32.CallNextHookEx.restype = ctypes.c_ssize_t
    _u32.CallNextHookEx.argtypes = (w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM)
    _u32.GetCursorPos.argtypes = (ctypes.POINTER(w.POINT),)
    _u32.WindowFromPoint.restype = w.HWND
    _u32.WindowFromPoint.argtypes = (w.POINT,)
    _u32.GetClientRect.argtypes = (w.HWND, ctypes.POINTER(w.RECT))
    _u32.GetWindowRect.argtypes = (w.HWND, ctypes.POINTER(w.RECT))
    _u32.GetDpiForWindow.argtypes = (w.HWND,)
    _u32.SystemParametersInfoW.argtypes = (w.UINT, w.UINT, w.LPVOID, w.UINT)
    _u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _u32.GetWindowLongPtrW.argtypes = (w.HWND, ctypes.c_int)
    _u32.SetWindowLongPtrW.restype = ctypes.c_void_p
    _u32.SetWindowLongPtrW.argtypes = (w.HWND, ctypes.c_int, ctypes.c_void_p)
    _u32.CallWindowProcW.restype = ctypes.c_ssize_t
    _u32.CallWindowProcW.argtypes = (ctypes.c_void_p, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _dwmapi = ctypes.WinDLL("dwmapi")
    _dwmapi.DwmSetWindowAttribute.argtypes = (w.HWND, w.DWORD, w.LPVOID, w.DWORD)
    _shell32 = ctypes.WinDLL("shell32")
    _shell32.SHQueryUserNotificationState.argtypes = (ctypes.POINTER(ctypes.c_int),)
    _k32 = ctypes.WinDLL("kernel32")

_WH_CALLWNDPROC = 4
_WM_SHOWWINDOW, _WM_MOUSEACTIVATE, _WM_WINDOWPOSCHANGING, _WM_STYLECHANGING = 0x18, 0x21, 0x46, 0x7C
_GWL_EXSTYLE, _GWLP_WNDPROC = -20, -4
_EX_TOOLWINDOW, _EX_APPWINDOW, _EX_NOACTIVATE = 0x80, 0x40000, 0x08000000
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE, _SWP_HIDEWINDOW = 0x1, 0x2, 0x10, 0x80


def busy() -> bool:
    """Уведомлениям не время: программа на весь экран (игра, видео, презентация) или экран заблокирован."""
    state = ctypes.c_int()
    # 1 — QUNS_NOT_PRESENT, 2 — QUNS_BUSY, 3 — QUNS_RUNNING_D3D_FULL_SCREEN, 4 — QUNS_PRESENTATION_MODE
    return (IS_WINDOWS and _shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0
            and state.value in (1, 2, 3, 4))


class Popup:
    """Создаёт окно Slint — не сразу и, если цикл событий перезапускался, каждый раз новое. Поэтому оно находится по
    сообщению о показе, ещё невидимое, — по высоте: заголовок Slint ставит позже, а ширина зависит от текста и
    масштаба экрана. Своя оконная процедура держит место, стили и запрет активации. Всё — в потоке интерфейса."""

    def __init__(self) -> None:
        self._tall = 0.0   # логические пиксели
        self._hook = self._prev = self._hwnd = None
        if IS_WINDOWS:   # ссылки обязательны: иначе GC соберёт колбэки
            self._on_hook, self._on_message = _HOOKPROC(self._sent), _WNDPROC(self._message)

    def watch(self, height: float) -> None:
        """Перед показом окна Slint высотой height."""
        self._tall = height
        if IS_WINDOWS and not self._hook:
            self._hook = _u32.SetWindowsHookExW(_WH_CALLWNDPROC, self._on_hook, None, _k32.GetCurrentThreadId())

    def unwatch(self) -> None:
        """Окно нашлось или уже не нужно."""
        if self._hook:
            _u32.UnhookWindowsHookEx(self._hook)
            self._hook = None

    def hovered(self) -> bool:
        """Курсор над окном."""
        at = w.POINT()
        return bool(self._hwnd and _u32.GetCursorPos(ctypes.byref(at)) and _u32.WindowFromPoint(at) == self._hwnd)

    def _sent(self, code: int, wparam: int, lparam: int) -> int:
        if code == 0:
            sent = ctypes.cast(lparam, ctypes.POINTER(_Sent)).contents
            if sent.message == _WM_SHOWWINDOW and sent.wParam and self._is_ours(sent.hwnd):
                self.unwatch()
                self._adopt(sent.hwnd)
        return _u32.CallNextHookEx(None, code, wparam, lparam)

    def _is_ours(self, hwnd: int) -> bool:
        rect, scale = w.RECT(), (_u32.GetDpiForWindow(hwnd) or 96) / 96
        _u32.GetClientRect(hwnd, ctypes.byref(rect))
        return abs(rect.bottom - self._tall * scale) <= 1

    def _adopt(self, hwnd: int) -> None:
        self._hwnd = hwnd
        proc = ctypes.cast(self._on_message, ctypes.c_void_p)
        if _u32.GetWindowLongPtrW(hwnd, _GWLP_WNDPROC) == proc.value:
            return
        self._prev = _u32.SetWindowLongPtrW(hwnd, _GWLP_WNDPROC, proc)
        _u32.SetWindowLongPtrW(hwnd, _GWL_EXSTYLE, _u32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE))  # правит _message
        corner, edge = ctypes.c_int(2), w.DWORD(_EDGE)   # DWMWCP_ROUND
        # 33 — DWMWA_WINDOW_CORNER_PREFERENCE, 34 — DWMWA_BORDER_COLOR: до Windows 11 не действуют
        _dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), 4)
        _dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(edge), 4)

    def _message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == _WM_MOUSEACTIVATE:
            return 3   # MA_NOACTIVATE: щелчок доходит до окна, но не забирает ввод
        if msg == _WM_STYLECHANGING and ctypes.c_int(wparam).value == _GWL_EXSTYLE:  # winit ставит свои при показе
            style = ctypes.cast(lparam, ctypes.POINTER(w.DWORD))   # STYLESTRUCT: прежний, новый
            style[1] = style[1] & ~_EX_APPWINDOW | _EX_TOOLWINDOW | _EX_NOACTIVATE
        elif msg == _WM_WINDOWPOSCHANGING:
            pos = ctypes.cast(lparam, ctypes.POINTER(_WindowPos)).contents
            pos.flags |= _SWP_NOACTIVATE
            if not pos.flags & _SWP_HIDEWINDOW:
                self._to_corner(hwnd, pos)
        return _u32.CallWindowProcW(self._prev, hwnd, msg, wparam, lparam)

    def _to_corner(self, hwnd: int, pos: _WindowPos) -> None:
        """Правый нижний угол основного экрана над панелью задач — при показе и любой смене размера."""
        area, rect = w.RECT(), w.RECT()
        _u32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)   # SPI_GETWORKAREA
        if pos.flags & _SWP_NOSIZE:
            _u32.GetWindowRect(hwnd, ctypes.byref(rect))
            width, height = rect.right - rect.left, rect.bottom - rect.top
        else:
            width, height = pos.cx, pos.cy
        margin = _MARGIN * (_u32.GetDpiForWindow(hwnd) or 96) // 96
        pos.x, pos.y = area.right - margin - width, area.bottom - margin - height
        pos.flags &= ~_SWP_NOMOVE
