# Windows и сборка

## winapi

- Сторонние пакеты — только лёгкие: `psutil` (`common/processes.py`: процессы, владельцы сокетов, строка запуска; работает и на Linux), `urllib3` (`loopback.proxied_get`: HTTPS через порт группы, без зависимостей). Остальное — ctypes: в psutil и Slint этого нет, а `pywin32` (десятки МБ) и `pystray` (нужен Pillow, меню собирается заранее) тяжелее своего кода.
- `common/winapi.py` (Job Object, mutex, тёмный заголовок, выбор файла, значок exe, UAC) и `common/wintray.py` (трей `Shell_NotifyIconW`) на Linux — заглушки, в песочнице не исполняются; `is_admin` на Linux — `euid == 0`.
- Для ctypes-функций с дескрипторами обязательно задавать `argtypes`/`restype` (64-битные HWND/HANDLE). Ссылку на WNDPROC-колбэк держать в объекте, иначе её соберёт GC.
- Сообщение до создания окна, выбор файла (`save_as` — диалог «Сохранить как»), тёмный заголовок и вывод окна на передний план — `winapi` (`message_box`, `pick_file` — в пуле `pick` окна, `style_windows`).
- Название и значок exe — `winapi.exe_info`: FileDescription из ресурсов версии (язык из `\VarFileInfo\Translation`, иначе английский) и первый большой значок (`ExtractIconExW`, пиксели — `GetDIBits`) в RGBA; значок без альфа-канала (старый формат с маской) не берётся — вместо него буква. В песочнице не исполняется — проверять на Windows.
- Дерево процессов (`processes.tree`, для `Children`) — `winapi.process_list`: `NtQuerySystemInformation(SystemProcessInformation)` одним вызовом, разбор записей x64 по смещениям (`_process_entries`, тест — на синтетическом буфере); доступ к процессам не нужен. Путь — `psutil.Process.exe` один раз на процесс (кэш по pid и времени запуска). В песочнице не исполняется — проверять на Windows.
- Процесс соединения sing-box — `processes.socket_owners` (`psutil.net_connections`) по локальному адресу и порту соединения, строка запуска — `processes.command_line`: psutil отдаёт аргументы списком, в Windows строка собирается обратно `subprocess.list2cmdline` (кавычки могут отличаться от исходных). К процессу с правами выше доступа нет — строка пустая.
- Значок: окна — `xrayhub.png` (`MainWindow.icon` в `app.slint`) и поверх него `xrayhub.ico` через `WM_SETICON` (`winapi.style_windows(icon=…)` после показа: в сборке PyInstaller в заголовке без этого — значок Windows по умолчанию; размеры `SM_CXSMICON` и `SM_CXICON`), трея — `xrayhub.ico` размером `SM_CXSMICON` (зависит от масштаба экрана), exe — `icon` в `deploy/config/xrayhub.spec`. При запуске из python (`sys.frozen` нет) `run.pyw` задаёт свой AppUserModelID (`winapi.set_app_id`), иначе панель задач группирует окно с python и показывает его значок.
- Окно трея — верхнего уровня (не message-only): только такие получают `TaskbarCreated` после перезапуска Проводника; при запуске с правами администратора оно пропускается `ChangeWindowMessageFilterEx`.
- Закрытие окна крестиком завершает цикл Slint: с треем и «Закрывать в трей» `MainWindow.run` запускает его снова, окно остаётся скрытым.
- «Показать» из трея — `MainWindow.show` и `winapi.style_windows(front=True)`. Окно, скрытое чужой программой (Tray It! и т. п.: `ShowWindow(SW_HIDE)` мимо Slint), Slint считает видимым, `show` его не показывает — показывает `style_windows` по дескриптору, запомненному при последнем показе.
- Меню трея: число работающих групп, подменю «Приложения» (приложения с правилами, у каждого — куда перевести), «Открыть XrayHub», «Выход». Собирается при каждом открытии в потоке трея (`gui/tray.py` → `wintray.Tray`): только чтение состояния, без объектов Slint; пункт возвращается событием `tray` (`MainWindow._on_tray`).

## Лог

- `common/applog.py`, файл `Store.log` (`log\xrayhub.log` рядом с каталогом состояния, то есть у exe; вне Windows — в каталоге состояния; каталог создаёт `Store`); `applog.start` — в `run.pyw` до запуска потоков. Туда идут строки страницы «Лог» (`LogPage.append`), исключения `sys.excepthook`, `threading.excepthook`, `sys.unraisablehook` и стеки потоков Python при аварийном завершении (`faulthandler`).
- Без консоли (pythonw, exe) stdout/stderr — в тот же файл: дескрипторы CRT (`os.dup2`) и стандартные дескрипторы Win32 (`winapi.redirect_std`). Нативный код (паника Rust в Slint) пишет в дескриптор Win32, а не CRT; аварийное завершение после паники faulthandler не ловит — в логе остаётся её текст.

- Время строки — в начале: на странице до секунд, в файле с датой и миллисекундами; вывод xray — с префиксом `[xray]`, без своего времени. Нормальный выход — последняя строка «выход». Файл больше 1 МБ при запуске переименовывается в `xrayhub.old.log`; больше 8 МБ во время работы — копируется туда и очищается (открытый файл Windows не переименует). В `.old.log` — прошлый сеанс или предыдущие 8 МБ текущего.
- `Settings.debug` (только в state.json, в интерфейсе нет): страница «Адреса и сети» (`docs/gui.md`) и строка «запуск до окна: N мс» — на Windows с создания процесса (у exe — с загрузчика PyInstaller), иначе с начала `run.pyw` (там `create_time` psutil неточен на доли секунды). Основное время — компиляция `gui/ui/*.slint` (`ui.load`): привязка Python компилирует разметку при каждом запуске и только в потоке интерфейса.

## Сборка exe

- PyInstaller в режиме onedir (`XrayHub\` с `XrayHub.exe` и `_internal\`): onefile при каждом запуске распаковывается во временный каталог, в том числе посредник sing-box под UAC, и чаще ловит ложные срабатывания антивирусов. Собирается только под ОС, на которой запущен PyInstaller.
- Из корня: `pyinstaller --noconfirm deploy/config/xrayhub.spec` (bat — в `deploy/`, конфиги — в `deploy/config/`, версия — `requirements-build.txt`; `build/`, `dist/` — в корне).
- `deploy/run_build.bat` — сборка в `deploy/dist/XrayHub/`; `xray_config/` сборки на время PyInstaller переносится в `deploy/dist/xray_config/` и возвращается (`--noconfirm` удаляет `dist/XrayHub/` целиком). Остался `dist/xray_config/` от прерванной сборки — при следующей вернётся сам; есть оба — скрипт останавливается.
- Только x64: колёс slint под win32 и win_arm64 нет (на Windows 11 ARM — эмуляция x64). Нужна Windows 10+: `slint.pyd` загружает `d3d12.dll` при старте.
- VC++ runtime (`msvcp140.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`) PyInstaller берёт с машины сборки, в `_internal\` он загружается раньше системного. Нет его — спецификация (`_check_vc_runtime`) останавливает сборку; `msvcp140` старше 14.40 — тоже: собранное новее (slint) падает на `std::mutex`. Исправление — свежий VC++ Redistributable x64 на машине сборки.
- `excludes` спецификации: кроме ненужного (`tkinter`, `unittest`…) — пакеты, с которыми PyInstaller добавляет runtime-хуки, выполняемые при каждом запуске до `run.pyw`: setuptools (`import setuptools`, ~100 мс; попадает через `backports.zstd` в urllib3) и `multiprocessing` (через `concurrent.futures.process`, у нас только потоки). После обновления зависимостей — проверить вывод PyInstaller: `Including run-time hook` должен быть только `pyi_rth_inspect`.
- Ресурсы (не `.py`) код ищет от `common.paths.ROOT` (`ASSETS`, `LOCALES`, `CONFIG`), файлы `gui/` — от `__file__` своего модуля; в сборке они лежат в `_internal/` по тем же путям и перечислены в `datas` спецификации: новый каталог или файл ресурсов вне `assets/`, `gui/ui/*.slint`, `gui/ui/icons/*.svg`, `locales/*.toml` — добавить туда.
- Ядра сборки — `deploy/fetch_cores.py` после PyInstaller (`run_build.bat`): архивы версий из `deploy/config/cores.toml` (url, sha256, files — какие файлы архива взять), кэш `deploy/build/cores/`, файлы — в `dist/XrayHub/bin/<имя>/`, перечень лицензий и исходников — `bin/THIRD-PARTY.txt`. Имя каталога без версии: путь, запомненный в настройках, переживает обновление ядра. Текст лицензии, которого нет в архиве (GPL у sing-box), — `licenses` в `cores.toml`: имя в `bin/<имя>/` → путь от корня репозитория (`LICENSE`). Ядра — отдельные программы без изменений (xray — MPL-2.0, sing-box — GPL-3.0-or-later): с файлами ядер в `bin/` должны лежать их лицензии.
- Поиск ядер (`exes.find_exe`): рядом с другим ядром, каталог программы, `bin/<имя>/` (из сборки), `core/` (запуск из исходников), PATH. Найденный путь сохраняется в настройках при первом запуске; другое ядро — только выбором пути в «Настройках».
- `cores.toml` — проверенные версии ядер: он в `datas` сборки, `exes.untested` сравнивает с ним версию ядра при сохранении настроек (`Controller.check_cores`, жёлтый тост). Новая версия ядра — только через `cores.toml` после проверки.
- Каталог программы (`core/` и т. п.) — от `sys.argv[0]`, не от `__file__`. В сборке `sys.frozen`, `sys.executable` — сам exe (`helper.spawn`).
- Версия — `deploy/config/version.txt`, `X.Y.Z`: спецификация пишет её в ресурс версии exe (`_version_info`, только Windows) и кладёт файл в `datas` (её показывает «О программе»), `run_build_msi.bat` — в `Version` пакета.
- `LICENSE` (GPL-3.0-or-later) — рядом с exe как `LICENSE.txt` (`run_build.bat`): GPL требует текст лицензии вместе с программой, его открывает «О программе».

- Значок приложения — `assets/xrayhub.svg`; из него сделаны `xrayhub.png` (256×256, окно) и `xrayhub.ico` (16–256 px: exe, трей). Изменили SVG — пересоздать оба файла.

## MSI

- `deploy/run_build_msi.bat [культура]` → `deploy/dist/XrayHub-<версия>-<культура>.msi`: exe собирается один раз, MSI — для каждой `deploy/config/*.wxl` (с аргументом — для одной), параллельно: `deploy/pack_msi.py` запускает `wix build` всех культур сразу, у каждой свой промежуточный каталог `deploy/build/wix-<культура>`, вывод — по культурам после завершения. Описание пакета — `deploy/config/xrayhub.wxs` (WiX v7, `wix build` с `WixToolset.UI.wixext`; пути, версия, культура — переменные препроцессора `App`, `Root`, `Version`, `Culture`). Строки пакета — `deploy/config/<культура>.wxl`, остальной текст мастера — из расширения. Новая культура — свой `.wxl` и ветка строк в `uninstall.bat`.
- Установка per-user, по умолчанию в `%LocalAppData%\Programs\XrayHub`: состояние (`Store._app_dir`) и `core/` рядом с exe требуют каталога, доступного на запись. В Program Files без переноса состояния в `%APPDATA%` не работает, прав администратора у per-user MSI нет.
- Мастер — `WixUI_InstallDir`; при обновлении (`WIX_UPGRADE_DETECTED`) — без лицензии и выбора каталога. Страница лицензии — `WixUILicenseRtf`: `deploy/license_rtf.py` собирает RTF из `LicenseNotice` в `.wxl` и `LICENSE`, склеивая строки абзацев (жёсткие переносы по 72 символа в узком окне мастера рвали бы строки дважды); не-ASCII — `\uN?`. Переходы переопределены `Publish` с `Order="99"`: из нескольких `NewDialog` срабатывает последний.
- `HKCU\Software\XrayHub` (компонент ярлыков, удаляется с программой): `InstallDir` — по нему `RegistrySearch` возвращает `INSTALLFOLDER` при обновлении; `ProductCode`, `Culture` — для `uninstall.bat`.
- В MSI — только `XrayHub.exe`, `_internal\`, `bin\`, `LICENSE.txt` (`Files`) и `deploy/uninstall.bat`; `bin\` MSI обновляет и удаляет вместе с программой. Новые файлы сборки попадают туда сами, `xray_config/`, `core/` и прочее рядом с exe в `dist/` — нет, установщик их и не удаляет. Новый файл или каталог PyInstaller в корне onedir (рядом с exe) — добавить в `Files`.
- `uninstall.bat` перезапускается копией из `%TEMP%` (msiexec удаляет и его), `taskkill /f` закрывает XrayHub перед `msiexec /x`. Данные удаляются только при коде выхода 0 или 3010, причём только `xray_config\` и `core\`; сам каталог — только если он пуст, ведь его мог выбрать пользователь.
- `UpgradeCode` постоянен: по нему `MajorUpgrade` удаляет прежнюю версию. Версия для обновления должна расти в первых трёх числах. `AllowSameVersionUpgrades`: пересборка той же версии заменяет установленную, а не ставится второй копией.

### Окружение WiX

Нужны .NET SDK 8+, WiX и его расширение UI той же версии:

```
dotnet tool install --global wix --version 7.0.1
wix extension add -g WixToolset.UI.wixext/7.0.1
wix eula accept wix7
```

- WiX v7 не собирает без принятия EULA [Open Source Maintenance Fee](https://docs.firegiant.com/wix/osmf/).
- «No NuGet sources are defined or enabled» (свежий .NET SDK без источников) — `dotnet nuget add source https://api.nuget.org/v3/index.json -n nuget.org`; nuget.org есть, но выключен, — `dotnet nuget enable source nuget.org`.
- `wix` ставится в `%USERPROFILE%\.dotnet\tools`; уже открытый терминал (и терминал IDE до перезапуска IDE) этот каталог в PATH не видит: PowerShell — `$env:Path += ";$env:USERPROFILE\.dotnet\tools"`, cmd — `set "PATH=%PATH%;%USERPROFILE%\.dotnet\tools"`.

### Установка и удаление

- Мастер: приветствие, лицензия, каталог, установка, «Запустить XrayHub». В «Пуске» — папка XrayHub с ярлыками программы и «Удалить XrayHub». Без мастера: `msiexec /i XrayHub-<версия>-<культура>.msi /qb INSTALLFOLDER=<путь>`.
- Новая версия ставится поверх старой в тот же каталог, без лицензии и выбора каталога. `xray_config\` и `core\` при обновлении сохраняются.
- `AUTOSTART=1` — запуск программы после установки (`InstallExecuteSequence`, после `InstallFinalize`): у `/passive` нет последней страницы мастера.
- «Удалить XrayHub» в «Пуске» (`uninstall.bat`) по вопросу удаляет и `xray_config\`, `core\`; «Параметры → Приложения» удаляет только установленные файлы.

## Выпуск

MSI и сборка в git не коммитятся (`dist/` в `.gitignore`) — их выкладывают в GitHub Releases:

1. Увеличить версию в `deploy/config/version.txt`, закоммитить в `master`.
2. На Windows: `deploy\run_build_msi.bat` → `deploy\dist\XrayHub-<версия>-<культура>.msi` для всех языков.
3. Тег `v<версия>` на этом коммите, релиз с ним на GitHub (Releases → Draft a new release, не pre-release), файлы `.msi` — в Assets релиза под именами сборки. Исходный код релиза GitHub прикладывает сам: для GPL этого достаточно, ссылки на исходники ядер — в `bin\THIRD-PARTY.txt`.

### Обновление из программы

`app/services/updates.py`, кнопки — «О программе» (`pages/about.py`), раз в сутки — `Updates.due` (таймер страницы, время последней удачной проверки — `update_checked` в state.json).

- Последний релиз — `api.github.com/repos/AleksandrLn/XrayHub/releases/latest` (без черновиков и pre-release). Новее — если номер тега `v<X.Y.Z>` больше `version.txt`; ответ 404 — опубликованных релизов нет, «установлена последняя версия».
- MSI — `XrayHub-<версия>-<Culture>.msi`, Culture — из `HKCU\Software\XrayHub` (`winapi.installed`), нет такого файла — `en-US`. SHA-256 — `digest` файла в ответе API (GitHub считает его сам); без него MSI не скачивается. Программа запущена не из `InstallDir` — только страница релиза.
- Запрос к API и скачивание — `fetch.any_way`: системный прокси Windows (если задан), напрямую, порт работающей группы (выбранной, иначе первой; `Controller._group_port`); прошёл не с первого пути — строка «Лога» с ошибками прежних. Ответ с кодом не 2xx (`fetch.HttpStatus`) другими путями не повторяется: сервер ответит так же.
- MSI скачивается в `%TEMP%\XrayHub-update\`, затем окно закрывается, `run.pyw` после `Controller.close` (ядра остановлены, посредник sing-box вышел — файлы свободны) запускает `Updates.install_command` (`winapi.start_detached`: вне Job Object, переживает программу; рабочий каталог — `%TEMP%`, иначе `cmd` держал бы каталог программы) и сразу выходит через `os._exit`: обычный выход ждёт задач пулов, а живой процесс держит свои файлы и mutex — новая версия, запущенная MSI, закрылась бы как второй экземпляр.
- `install_command` — `cmd /c start /wait msiexec /i … /qb-! /norestart AUTOSTART=1`: полоса прогресса без «Отмена» (`!`) и без итогового окна (`-`). Код выхода msiexec не 0 и не 3010 (установка не удалась, откат вернул прежнюю версию) — `cmd` запускает прежний `XrayHub.exe`.
- Работает sing-box — «Обновить» сначала предупреждает: от выхода до запуска sing-box новой версией (с её запросом UAC) TUN нет, приложения правил идут напрямую.
