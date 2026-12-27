# Windows, сборка, выпуск

## winapi

- Сторонние пакеты — только лёгкие: `psutil` (`common/processes.py`), `urllib3` (`loopback.proxied_get`). Остальное — ctypes (`common/winapi.py`, `common/wintray.py`): `pywin32` и `pystray` тяжелее своего кода. На Linux это заглушки, в песочнице не исполняются — проверять на Windows; `is_admin` на Linux — `euid == 0`.
- У ctypes-функций с дескрипторами — обязательно `argtypes`/`restype` (64-битные HWND/HANDLE). Ссылку на WNDPROC-колбэк держать в объекте, иначе её соберёт GC.
- Название и значок exe — `winapi.exe_info`: FileDescription из ресурсов версии и первый большой значок в RGBA; значок без альфа-канала не берётся — вместо него буква.
- Процесс соединения и его предков находит роутер (`docs/router.md`). Строка запуска (`processes.command_line`) — psutil: он отдаёт её списком, в Windows она собирается обратно `subprocess.list2cmdline` (кавычки могут отличаться). К процессу с правами выше доступа нет — строка пустая.
- Значок окна — `xrayhub.png` в `app.slint` и поверх него `xrayhub.ico` через `WM_SETICON` после показа (`winapi.style_windows(icon=…)`): в сборке PyInstaller без этого в заголовке — значок Windows по умолчанию. Из python (без `sys.frozen`) `run.pyw` задаёт свой AppUserModelID, иначе панель задач группирует окно с python.
- Значок приложения — `assets/xrayhub.svg`; из него сделаны `xrayhub.png` (256×256) и `xrayhub.ico` (16–256 px). Изменили SVG — пересоздать оба.

## Окно и трей

- Окно трея — верхнего уровня, не message-only: только такие получают `TaskbarCreated` после перезапуска Проводника; при запуске с правами администратора сообщение пропускается `ChangeWindowMessageFilterEx`.
- Закрытие крестиком завершает цикл Slint: с «Закрывать в трей» `MainWindow.run` запускает его снова, окно остаётся скрытым.
- Окно, скрытое чужой программой (Tray It! — `ShowWindow(SW_HIDE)` мимо Slint), Slint считает видимым, и его `show` ничего не делает: показывает `style_windows(front=True)` по дескриптору, запомненному при последнем показе.
- Меню трея собирается при каждом открытии в потоке трея (`gui/tray.py`): только чтение состояния, без объектов Slint; выбранный пункт приходит событием `tray`.

## Автозапуск

- `common/autostart.py`: значение `XrayHub` в `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` — `"XrayHub.exe" --minimized` (из исходников — pythonw `run.pyw`).
- Состояние компьютера: только в реестре, не в state.json и не в архиве. MSI его не создаёт; удаление MSI (не обновление) убирает значение (`RemoveAutostart`).
- Права администратора не нужны, но sing-box под UAC: с включённой маршрутизацией запрос UAC — при каждом входе. Без запроса — задача планировщика с наивысшими правами; её создание требует прав администратора.

## Лог

- `common/applog.py`, файл `log\xrayhub.log` рядом с каталогом состояния (вне Windows — в нём). `applog.start` — в `run.pyw` до запуска потоков. В файл идут строки «Лога», необработанные исключения всех потоков, ошибки обработчиков событий ядер (`CoreEvents.send`) и стеки при аварийном завершении (`faulthandler`).
- Без консоли (pythonw, exe) stdout/stderr — в тот же файл: и дескрипторы CRT, и стандартные дескрипторы Win32 (`winapi.redirect_std`). Паника Rust в Slint пишет в дескриптор Win32; аварийное завершение после неё faulthandler не ловит — в логе остаётся её текст.
- В файле — время с датой и миллисекундами. Нормальный выход — последняя строка «выход». Больше 1 МБ при запуске — переименовывается в `xrayhub.old.log`; больше 8 МБ в работе — копируется туда и очищается (открытый файл Windows не переименует).
- `Settings.debug` (только в state.json) добавляет строку «запуск до окна: N мс». Основное время запуска — компиляция `gui/ui/*.slint`: привязка Python компилирует разметку при каждом запуске и только в потоке интерфейса.

## Сборка exe

- Из корня: `pyinstaller --noconfirm deploy/config/xrayhub.spec`; на Windows — `deploy/run_build.bat` (сборка в `deploy/dist/XrayHub/`, `xray_config/` сборки на это время переносится и возвращается).
- PyInstaller в режиме onedir: onefile распаковывается при каждом запуске, в том числе посредник роутера под UAC, и чаще ловит ложные срабатывания антивирусов.
- Только x64 (колёс slint под win32 и arm64 нет), Windows 10+ (`slint.pyd` загружает `d3d12.dll`).
- VC++ runtime PyInstaller берёт с машины сборки, и в `_internal\` он загружается раньше системного. Нет его или `msvcp140` старше 14.40 — спецификация (`_check_vc_runtime`) останавливает сборку: slint падает на `std::mutex`. Исправление — свежий VC++ Redistributable x64.
- `excludes` спецификации убирают и пакеты с runtime-хуками, которые выполняются при каждом запуске: setuptools (~100 мс, приходит через `backports.zstd` в urllib3) и `multiprocessing`. После обновления зависимостей в выводе PyInstaller `Including run-time hook` должен быть только `pyi_rth_inspect`.
- Ресурсы ищутся от `common.paths.ROOT` (`ASSETS`, `LOCALES`, `CONFIG`), файлы `gui/` — от `__file__` модуля. Новый каталог или файл ресурсов — в `datas` спецификации.
- Каталог программы (`core/` и т. п.) — от `sys.argv[0]`, не от `__file__`. В сборке `sys.executable` — сам exe.
- Версия — `deploy/config/version.txt` (`X.Y.Z`): спецификация пишет её в ресурс exe и кладёт файл в сборку, MSI — в `Version`.
- `LICENSE` — рядом с exe как `LICENSE.txt`: GPL требует текст лицензии вместе с программой.

### Ядра

- `router/build.bat` — до PyInstaller (нужен Go, `docs/router.md`): `sb-router.exe` → `dist/XrayHub/bin/sb-router/`.
- `deploy/fetch_cores.py` после PyInstaller: архивы версий из `deploy/config/cores.toml` (url, sha256, какие файлы взять) → `dist/XrayHub/bin/<имя>/`, перечень лицензий и исходников — `bin/THIRD-PARTY.txt`. Каталог — без версии: путь в настройках переживает обновление ядра.
- Новая версия ядра — только через `cores.toml` после проверки: другая версия — предупреждение при сохранении настроек.
- Поиск ядер (`exes.find_exe`): рядом с другим ядром, каталог программы, `bin/<имя>/`, `core/` (запуск из исходников), PATH. Найденный путь сохраняется в настройках при первом запуске.

## MSI

- `deploy/run_build_msi.bat [культура]` → `deploy/dist/XrayHub-<версия>-<культура>.msi`: exe собирается один раз, MSI всех `deploy/config/*.wxl` — параллельно (`deploy/pack_msi.py`). Описание пакета — `deploy/config/xrayhub.wxs` (WiX v7). Новая культура — свой `.wxl` и ветка строк в `uninstall.bat`.
- Установка per-user, по умолчанию `%LocalAppData%\Programs\XrayHub`: состояние и `core/` рядом с exe требуют каталога с правом записи, поэтому не Program Files.
- В MSI — `XrayHub.exe`, `_internal\`, `bin\`, `LICENSE.txt` и `uninstall.bat`. Новый файл или каталог в корне onedir — добавить в `Files`. `xray_config\` и `core\` установщик не ставит и не удаляет.
- Ярлыки: папка «XrayHub» в «Пуске» (программа и «Удалить XrayHub») и рабочий стол. Запись MSI в «Параметры → Приложения» скрыта (`ARPSYSTEMCOMPONENT`), вместо неё — своя в `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\XrayHub` (`ArpEntry`): «Удалить» запускает `uninstall.bat`, «Изменить» и «Восстановить» нет.
- `HKCU\Software\XrayHub`: `InstallDir` (по нему обновление ставится в тот же каталог), `ProductCode`, `Culture` (для `uninstall.bat` и обновления из программы).
- Страница лицензии — RTF из `LicenseNotice` в `.wxl` и `LICENSE` (`deploy/license_rtf.py`). Переходы мастера переопределены `Publish` с `Order="99"`: из нескольких `NewDialog` срабатывает последний.
- `UpgradeCode` постоянен, версия для обновления растёт в первых трёх числах; `AllowSameVersionUpgrades` — пересборка той же версии заменяет установленную.
- `AUTOSTART=1` — запуск после установки (у `/passive` нет последней страницы мастера). Без мастера: `msiexec /i XrayHub-<версия>-<культура>.msi /qb INSTALLFOLDER=<путь>`.
- «Удалить XrayHub» в «Пуске» (`uninstall.bat`) перезапускается копией из `%TEMP%`, закрывает XrayHub и после успешного `msiexec /x` удаляет `log\`, а по вопросу — и `xray_config\`, `core\`; сам каталог — только пустой. Так же удаляет «Параметры → Приложения»; `msiexec /x` напрямую — только установленные файлы.

### Окружение WiX

Нужны .NET SDK 8+, WiX и расширение UI той же версии:

```
dotnet tool install --global wix --version 7.0.1
wix eula accept wix7
wix extension add -g WixToolset.UI.wixext/7.0.1
```

- «No NuGet sources are defined» — `dotnet nuget add source https://api.nuget.org/v3/index.json -n nuget.org` (или `dotnet nuget enable source nuget.org`).
- `wix` ставится в `%USERPROFILE%\.dotnet\tools`; открытый терминал его в PATH не видит до перезапуска.

## Выпуск

MSI и сборка в git не коммитятся, их выкладывают в GitHub Releases:

1. Увеличить версию в `deploy/config/version.txt` (новые возможности — вторая цифра, третья — с нуля; только исправления — третья), закоммитить в `master`.
2. На Windows: `deploy\run_build_msi.bat`.
3. Тег `v<версия>`, релиз на GitHub с отметкой pre-release, `.msi` — в Assets под именами сборки. Исходники GitHub прикладывает сам, ссылки на исходники ядер — в `bin\THIRD-PARTY.txt`.
4. Проверить обновление (`docs/testing.md`, «Обновление на Windows») и снять отметку: те же MSI получат все. Нашлась ошибка — новая версия с шага 1, pre-release удалить.

### Обновление из программы

`app/services/updates.py`, кнопки — «О программе», проверка раз в сутки (`update_checked` в state.json).

- Последний релиз — `api.github.com/repos/AleksandrLn/XrayHub/releases/latest`. Новее — если тег `v<X.Y.Z>` больше `version.txt`; 404 — релизов нет. При `Settings.debug` — `…/releases`: наибольшая версия вместе с pre-release. «Обновить» запрашивает его снова и скачивает MSI последнего; запрос не удался — MSI найденного раньше.
- Тег pre-release — тоже `v<X.Y.Z>`: с суффиксом (`-rc1`) это не номер, такой релиз не предлагается.
- MSI — `XrayHub-<версия>-<Culture>.msi` языка установки (нет такого — `en-US`), сверка SHA-256 с `digest` из ответа API; без `digest` не скачивается, не совпал — кнопка снова проверяет обновления. Программа запущена не из `InstallDir` — только ссылка на релиз.
- Запросы — `fetch.any_way`: системный прокси Windows, напрямую, порт работающей группы. Ответ с кодом не 2xx другими путями не повторяется.
- Вопрос перед загрузкой — кратко из описания релиза (`updates._news`): первое предложение каждого пункта первого списка, до пяти пунктов. Поэтому главное — в начале, пункт начинается с сути, «Исправлено» отдельным разделом в вопрос не попадает.
- MSI скачивается в `%TEMP%\XrayHub-update\`. Работает sing-box — сначала блокируется сеть (ниже). После `Controller.close` (ядра остановлены, посредник вышел — файлы свободны) `run.pyw` запускает `install_command` вне Job Object (`winapi.start_detached`, рабочий каталог — `%TEMP%`) и выходит через `os._exit`: обычный выход ждёт пулы, а живой процесс держит файлы и mutex — новая версия закрылась бы как второй экземпляр.
- `install_command` без блокировки (sing-box не работал или пользователь согласился ставить без неё) — `msiexec /i … /qb-! /norestart AUTOSTART=1` (прогресс без «Отмена» и без итогового окна); msiexec завершился с ошибкой — запускается прежний `XrayHub.exe`.

#### Блокировка сети на время установки

Между остановкой прежнего sing-box и запуском нового TUN нет, и приложения правил пошли бы напрямую. Блокировка включается до остановки прежнего sing-box и снимается, когда новая версия подняла TUN. Сторож и консоль работают из копии программы в `%ProgramFiles%\XrayHub-update\`: каталог установки должен быть свободен, а подменить копию там без прав администратора нельзя. Копию удаляет сторож при выходе.

| Процесс | Права | Что делает |
|---|---|---|
| сторож `--update-guard` (`common/runtime/guard.py`) | администратор: запускает посредник sing-box, без нового UAC | держит фильтры `common/wfp.py`, пока открыто соединение с консолью |
| консоль `--update-console` (`common/runtime/updater.py`) | обычные: MSI per-user под другой учётной записью попал бы в её профиль | msiexec, запуск новой версии, меню при сбое |
| новая версия `--updated {"port", "token"}` | обычные | сообщает консоли состояние TUN: `{"running", "error"}` |

- `--updated` и его сообщения — договор между версиями: консоль — от прежней версии, программа — от новой. Не менять.
- Запрещено всё, входящее и исходящее, кроме localhost, xray и роутера (по пути exe), DHCP и обнаружения соседей IPv6. Программе разрешён UDP по IPv6: иначе `_ipv6_mode` новой версии решит, что маршрута IPv6 нет, и IPv6 пойдёт мимо TUN.
- Удалённый рабочий стол к этому компьютеру разрешён по порту из реестра (`winapi.rdp_port`). Другие средства удалённого доступа (SSH, AnyDesk) обрываются.
- Фильтры — в динамическом сеансе WFP: Windows снимает их, когда сторож завершился или упал, и при перезагрузке.
- Сбой (msiexec, программа закрылась, TUN не поднялся, 90 с без ответа) — меню консоли, сеть заблокирована до ответа. TUN поднялся при открытом меню — блокировка снимается сама; закрыть консоль — тоже снять.
- Заблокировать не удалось — вопрос, ставить ли без блокировки (`Updates.UNGUARDED`).
- Журнал msiexec — `%TEMP%\XrayHub-update\XrayHub-<версия>-<Culture>.log`.
- Запуск с `--updated` включает маршрутизацию (`Controller.updated`): отказ UAC выключает её в настройках, и «запустить ещё раз» не поднял бы TUN.
- Проверка на Windows — `scripts/check_update_guard.py`, вручную — `docs/testing.md`, «Обновление на Windows».
