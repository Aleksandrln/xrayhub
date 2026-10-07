# Windows и сборка

## winapi

- `common/winapi.py` (Job Object, трей `Shell_NotifyIconW`, mutex, тёмный заголовок, UAC) на Linux — заглушки, в песочнице не исполняется; `processes` на Linux читает `/proc`, `is_admin` — `euid == 0`.
- Для ctypes-функций с дескрипторами обязательно задавать `argtypes`/`restype` (64-битные HWND/HANDLE). Ссылку на WNDPROC-колбэк держать в объекте, иначе её соберёт GC.
- Сообщение до создания окна, выбор файла, тёмный заголовок и вывод окна на передний план — `winapi` (`message_box`, `pick_file` — в отдельном потоке, `style_windows`).
- Название и значок exe — `winapi.exe_info`: FileDescription из ресурсов версии (язык из `\VarFileInfo\Translation`, иначе английский) и первый большой значок (`ExtractIconExW`) в RGBA; значок без альфа-канала получает прозрачность из маски. В песочнице не исполняется — проверять на Windows.
- Процесс соединения sing-box — `winapi.socket_owners` (`GetExtendedTcpTable`/`GetExtendedUdpTable` с PID, IPv4 и IPv6) по локальному адресу и порту соединения, строка запуска — `winapi.command_line` (`NtQueryInformationProcess`, `ProcessCommandLineInformation`, Windows 8.1+, права `PROCESS_QUERY_LIMITED_INFORMATION`). На Linux `socket_owners` пуст, `command_line` читает `/proc`. В песочнице не исполняется — проверять на Windows.
- Значок: окна — `xrayhub.png` (`MainWindow.icon` в `app.slint`), трея — `xrayhub.ico` размером `SM_CXSMICON` (зависит от масштаба экрана), exe — `icon` в `deploy/xrayhub.spec`. При запуске из python (`sys.frozen` нет) `run.pyw` задаёт свой AppUserModelID (`winapi.set_app_id`), иначе панель задач группирует окно с python и показывает его значок.
- Закрытие окна крестиком завершает цикл Slint: с треем и «Закрывать в трей» `MainWindow.run` запускает его снова, окно остаётся скрытым.
- Меню трея собирается при каждом открытии в потоке трея (`gui/tray.py` → `winapi.Tray`): только чтение состояния, без объектов Slint; пункт возвращается событием `tray` (`MainWindow._on_tray`).

## Сборка exe

- Из корня: `pyinstaller --noconfirm deploy/xrayhub.spec` (файлы сборки — в `deploy/`, версия — `requirements-build.txt`; `build/`, `dist/` — в корне).
- Ресурсы (не `.py`) код ищет через `__file__`; в сборке они лежат в `_internal/` по тем же путям и перечислены в `datas` спецификации: новый каталог или файл ресурсов вне `assets/`, `gui/ui/*.slint`, `gui/ui/icons/*.svg`, `gui/kit/texts.toml` — добавить туда.
- Каталог программы (`core/` и т. п.) — от `sys.argv[0]`, не от `__file__`. В сборке `sys.frozen`, `sys.executable` — сам exe (`exes.spawn_helper`).
