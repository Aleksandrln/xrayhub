# Windows и сборка

## winapi

- Сторонние пакеты — только лёгкие: `psutil` (`common/processes.py`: процессы, владельцы сокетов, строка запуска; работает и на Linux). Остальное — ctypes: в psutil и Slint этого нет, а `pywin32` (десятки МБ) и `pystray` (нужен Pillow, меню собирается заранее) тяжелее своего кода.
- `common/winapi.py` (Job Object, mutex, тёмный заголовок, выбор файла, значок exe, UAC) и `common/wintray.py` (трей `Shell_NotifyIconW`) на Linux — заглушки, в песочнице не исполняются; `is_admin` на Linux — `euid == 0`.
- Для ctypes-функций с дескрипторами обязательно задавать `argtypes`/`restype` (64-битные HWND/HANDLE). Ссылку на WNDPROC-колбэк держать в объекте, иначе её соберёт GC.
- Сообщение до создания окна, выбор файла (`save_as` — диалог «Сохранить как»), тёмный заголовок и вывод окна на передний план — `winapi` (`message_box`, `pick_file` — в пуле `pick` окна, `style_windows`).
- Название и значок exe — `winapi.exe_info`: FileDescription из ресурсов версии (язык из `\VarFileInfo\Translation`, иначе английский) и первый большой значок (`ExtractIconExW`, пиксели — `GetDIBits`) в RGBA; значок без альфа-канала (старый формат с маской) не берётся — вместо него буква. В песочнице не исполняется — проверять на Windows.
- Процесс соединения sing-box — `processes.socket_owners` (`psutil.net_connections`) по локальному адресу и порту соединения, строка запуска — `processes.command_line`: psutil отдаёт аргументы списком, в Windows строка собирается обратно `subprocess.list2cmdline` (кавычки могут отличаться от исходных). К процессу с правами выше доступа нет — строка пустая.
- Значок: окна — `xrayhub.png` (`MainWindow.icon` в `app.slint`), трея — `xrayhub.ico` размером `SM_CXSMICON` (зависит от масштаба экрана), exe — `icon` в `deploy/config/xrayhub.spec`. При запуске из python (`sys.frozen` нет) `run.pyw` задаёт свой AppUserModelID (`winapi.set_app_id`), иначе панель задач группирует окно с python и показывает его значок.
- Окно трея — верхнего уровня (не message-only): только такие получают `TaskbarCreated` после перезапуска Проводника; при запуске с правами администратора оно пропускается `ChangeWindowMessageFilterEx`.
- Закрытие окна крестиком завершает цикл Slint: с треем и «Закрывать в трей» `MainWindow.run` запускает его снова, окно остаётся скрытым.
- «Показать» из трея — `MainWindow.show` и `winapi.style_windows(front=True)`. Окно, скрытое чужой программой (Tray It! и т. п.: `ShowWindow(SW_HIDE)` мимо Slint), Slint считает видимым, `show` его не показывает — показывает `style_windows` по дескриптору, запомненному при последнем показе.
- Меню трея: число работающих групп, подменю «Приложения» (приложения с правилами, у каждого — куда перевести), «Открыть XrayHub», «Выход». Собирается при каждом открытии в потоке трея (`gui/tray.py` → `wintray.Tray`): только чтение состояния, без объектов Slint; пункт возвращается событием `tray` (`MainWindow._on_tray`).

## Лог

- `common/applog.py`, файл `Store.log` (`xrayhub.log` в каталоге состояния, каталог создаёт `Store`); `applog.start` — в `run.pyw` до запуска потоков. Туда идут строки страницы «Лог» (`LogPage.append`), исключения `sys.excepthook`, `threading.excepthook`, `sys.unraisablehook` и стеки потоков Python при аварийном завершении (`faulthandler`).
- Без консоли (pythonw, exe) stdout/stderr — в тот же файл: дескрипторы CRT (`os.dup2`) и стандартные дескрипторы Win32 (`winapi.redirect_std`). Нативный код (паника Rust в Slint) пишет в дескриптор Win32, а не CRT; аварийное завершение после паники faulthandler не ловит — в логе остаётся её текст.

## Сборка exe

- Из корня: `pyinstaller --noconfirm deploy/config/xrayhub.spec` (bat — в `deploy/`, конфиги — в `deploy/config/`, версия — `requirements-build.txt`; `build/`, `dist/` — в корне).
- `deploy/run_build.bat` — сборка в `deploy/dist/XrayHub/`; `xray_config/` сборки на время PyInstaller переносится в `deploy/dist/xray_config/` и возвращается (`--noconfirm` удаляет `dist/XrayHub/` целиком). Остался `dist/xray_config/` от прерванной сборки — при следующей вернётся сам; есть оба — скрипт останавливается.
- Ресурсы (не `.py`) код ищет через `__file__`; в сборке они лежат в `_internal/` по тем же путям и перечислены в `datas` спецификации: новый каталог или файл ресурсов вне `assets/`, `gui/ui/*.slint`, `gui/ui/icons/*.svg`, `locales/*.toml` — добавить туда.
- Каталог программы (`core/` и т. п.) — от `sys.argv[0]`, не от `__file__`. В сборке `sys.frozen`, `sys.executable` — сам exe (`helper.spawn`).
- Версия — `deploy/config/version.txt`, `X.Y.Z`: спецификация пишет её в ресурс версии exe (`_version_info`, только Windows), `build_msi.bat` — в `Version` пакета.

## MSI

- `deploy/build_msi.bat` → `deploy/dist/XrayHub-<версия>.msi`, описание пакета — `deploy/config/xrayhub.wxs` (WiX v7, `wix build`; пути и версия — переменные препроцессора `App`, `Root`, `Version`).
- Установка per-user в `%LocalAppData%\Programs\XrayHub`: состояние (`Store._app_dir`) и `core/` рядом с exe требуют каталога, доступного на запись; в Program Files без переноса состояния в `%APPDATA%` не работает.
- В MSI — только `XrayHub.exe` и `_internal\` (`Files`): новые файлы сборки попадают туда сами, `xray_config/`, `core/` и прочее рядом с exe в `dist/` — нет, установщик их и не удаляет. Новый файл или каталог PyInstaller в корне onedir (рядом с exe) — добавить в `Files`.
- `UpgradeCode` постоянен: по нему `MajorUpgrade` удаляет прежнюю версию. Версия для обновления должна расти в первых трёх числах.
