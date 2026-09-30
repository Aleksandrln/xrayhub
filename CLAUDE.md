# CLAUDE.md

Описание для пользователя и архитектура — в README.md, правила кода — в CODESTYLE.md. Здесь правила, которые не видны из кода.

## Команды

Python — всегда 3.14.7+ с Tk 9, в том числе для тестов и `py_compile`: синтаксис 3.12+ (`def f[T]`, `type X = …`) допустим. Системный python песочницы старше — окружение: свежий uv (`pip install --target <dir> uv`, у предустановленного старый список версий), `uv python install 3.14` (python-build-standalone, в нём Tk 9.0), venv с `pytest` и `sv-ttk`.

```
python -m pytest tests                    # юнит-тесты (xray не нужен)
python run.pyw                            # запуск с консолью
python -m py_compile run.pyw */*.py */*/*.py
```

Ядро для проверки конфигов: `xray run -test -format json -c stdin:` (конфиг в stdin). sing-box: `sing-box check -c sing-box.json` (конфиг, который пишет приложение, — в каталоге состояния рядом с `state.json`).

## Инварианты

- Пакеты: `common` (`runtime/`, `parser/`, `fetch`, `loopback`, `winapi`) не импортирует ничего из остального проекта, `engine` — только из `common`, `app` — из `common` и `engine`, `gui.kit` — только из себя. Проверяет `tests/test_layers.py`.
- Слои запуска (`common/runtime/`): `process.Process` (exe: процесс и разовые команды) ← `program.Program` (управление: вывод, ожидание) ← `xray.Xray` ← `engine.core.XrayCore` / `engine.probe`; `singbox.SingBox` ← `engine.router.Router` ← `engine.tunhost` (посредник). subprocess вызывается только в `common/runtime/process.py`.
- Один процесс xray на все порты. Порты меняются только через `XrayCore.apply` (полный набор «порт → фрагмент»): ядро само считает дифф с тем, что поднято в процессе. Прямые вызовы API из GUI или контроллера запрещены.
- Методы `XrayCore` блокирующие (запуск ждёт API до 10 с). Из GUI их вызывают только через `Controller._ops`: однопоточный executor, изменения ядра строго по очереди.
- Схема тегов (`in-`, `px-`, `obs-`, `bl-`, `r-` + port + gen) описана в `engine/xrayconf.py`. `burstObservatory` выбирает outbounds по префиксу `obs-`: в `assets/xray.toml` он задан переменной `${obs_prefix}`, значение — только `_OBS_PREFIX`. Литерал в шаблон не писать.
- `gen` уникален на каждое применение: при смене сервера старые и новые outbounds порта живут в процессе одновременно (`ado` новых → замена правил → `rmo` старых), одинаковый тег дал бы «existing tag found». Для неизменённого порта контроллер отдаёт в `apply` тот же фрагмент (`Controller._applied`), иначе дифф увидит новые теги и переключит порт заново.
- Правила и балансировщики заменяются целиком одним `adrules` без `-append`: так порт переключается внутри xray, без окна между вызовами API, когда трафик уходит в `block`, а старые балансировщики удаляются (по отдельности API их не удаляет). Поэтому `rules` и `balancers` в `[base.routing]` пустые, `_load_templates` это проверяет.
- Первый outbound базового конфига (`[[base.outbounds]]` в `assets/xray.toml`) — `block`. Не менять: иначе в момент смены сервера трафик уйдёт напрямую. `_load_templates` падает, если это не так.
- Шаблоны `assets/xray.toml` проходят через `_render` только сами. Данные серверов и подписок через `_render` не пускать: `${…}` в них будет воспринято как переменная.
- `XrayCore.active` — порты, реально поднятые в процессе (`_live`), от них считается дифф. Занятый другой программой порт остаётся в `fragments` и заново проверяется при следующем `apply`.
- sing-box (маршрутизация по приложениям) — отдельный процесс, xray не заменяет. Конфиг — только из `engine/singconf.py`, синтаксис sing-box 1.14 (версия закреплена в README). Новый конфиг — перезапуск процесса (`Router.apply`, тот же конфиг процесс не трогает). Конфиг считается в `Controller._sync_routing` в потоке `_ops` (набор поднятых портов: `Controller._applied` без `port_errors`), применяется в однопоточном `Controller._tun`. `Controller._sync` после портов всегда пересчитывает маршрутизацию.
- Порядок `route.rules` фиксирован (sniff → hijack-dns → свои процессы в direct → правила → reject при default block), `final` — всегда `direct`: block-outbound в 1.13 удалён. Процессы — `process_path_regex` с `(?i)`: `process_name` сравнивает имя с учётом регистра. В одном правиле sing-box `domain_suffix` и `ip_cidr` объединяются через OR, поэтому при обоих `ip_cidr` уходит во вложенное правило `logical and`.
- Приложение работает без прав администратора и не перезапускается ради них. Без прав `Controller.router` — `tunhost.RemoteRouter`: sing-box держит посредник `run.pyw --tun-helper`, запущенный через UAC (`winapi.run_as_admin`), связь — JSON-строки по сокету 127.0.0.1. Посредник запускает только конфиг вида singconf (`tunhost._check_config`): новые секции или пути к файлам в конфиге — добавить туда осознанно. Закрытие сокета — посредник останавливает sing-box и выходит, поэтому выход приложения — `router.close()`.
- Правило ссылается на порт по `Binding.id`. Порт выключен, удалён или не поднят — правило транслируется по `on_port_down`: socks на такой порт не отправляется (занятый порт слушает чужая программа).
- События из фоновых потоков идут в GUI только через `Controller.events` (queue). Опрос — `MainWindow._on_poll`: событие `kind` уходит в обработчик из `MainWindow._events`, исключение в нём не должно останавливать опрос. Исключения Tk-обработчиков идут в `MainWindow.report_callback_exception` → лог «[сбой] traceback» и тост (под pythonw stderr нет). Tk-виджеты трогает только главный поток.
- Tk 9 обязателен: `run.pyw` проверяет `tkinter.TkVersion`, используется `ttk.Entry(placeholder=…)`.
- Виджеты создаются хелперами `gui/kit/widgets.py` (`frame`, `label`, `button`, `entry`, `switch`, `combo`, `header`, `Line`, `tip`, `Form`, `TextBox`, `ScrollFrame`, `popup`) и `gui/kit/power.py` (`PowerButton`), а не `tk.*`/`ttk.*` напрямую. Хелпер берёт фон у родителя, контролам ttk (тема sv-ttk) подбирает стиль `theme.ttk_style(bg, base)`: ttk-виджет заливает свой прямоугольник фоном стиля, и на поверхности цвета, отличного от `BG`, без этого виден квадрат. Новую поверхность добавлять в `theme._SURFACES`.
- Тексты интерфейса (`gui/`, `run.pyw`, меню трея) — только в `gui/kit/texts.toml`, в коде `T.раздел.ключ`. `tests/test_texts.py` проверяет, что ключи из кода есть в файле и неиспользуемых нет, поэтому к ключам обращаться только литералом `T.a.b`. Сообщения контроллера (ошибки портов, события `error`/`info`) остаются в `app/controller.py`.
- Размеры элементов не зависят от текста и шрифта. Значки — SVG из `gui/kit/icons.py`, не символы (☰ ⚙ ⚡ Tk берёт из разных шрифтов, и они разного размера). Подпись, текст которой меняется или может не влезть (имена серверов, статусы, строка ядра), — `Line`: одна строка, лишнее обрезается «…». Кегли — 9 (вторичный текст), 10, 11 (заголовки секций и карточек), 16 (заголовок страницы).
- Контраст текста к фону карточки не ниже 4.5:1: новые цвета текста в `theme.py` проверять по этому порогу.
- Процесс DPI-aware (`winapi.dpi_aware`), Tk масштабирует только шрифты в пунктах. Все размеры в пикселях (отступы, ширины, `wraplength`, геометрия) — через `theme.px`. Отступы (`padding`) кнопок и полей sv-ttk задаёт в пикселях, `theme.setup` переопределяет их через `px`. Кнопка-значок без текста получает подсказку (`hint`).
- `theme.setup` снимает привязку sv-ttk `<<ThemeChanged>>` → `tk_setPalette`: в Tk 9 она перекрашивает все существующие виджеты, включая явно заданные цвета, а `<<ThemeChanged>>` шлёт и каждый `ttk::style configure`. Палитру sv-ttk (выделение текста, курсор, шрифт ttk) `setup` применяет сам, вызовом `configure_colors` до создания виджетов: событие до `update()` не доходит. Цвета — только из `theme.py`: `setup` подставляет их в `colors` sv-ttk, а `_tint` перекрашивает картинки sv-ttk (серые сдвигаются так, что фон sv-ttk становится `CARD`, синий акцент — в `ACCENT`). Нейтральные цвета — шкала Radix Colors slate (dark): новые оттенки брать из неё.
- Не называть методы виджетов `update`: это перекрывает `tk.Misc.update`.
- GUI: построение виджетов (`_build`/`build`) отдельно от обработчиков. Обработчик события виджета (command, bind, after, пункт меню, колбэк диалога) — метод `on_*` (`_on_*` у внутренних членов публичного класса), lambda только передаёт ему аргументы. Проверяет `tests/test_callbacks.py`.
- Tk привязывает Ctrl+V/C/X к латинским keysym, при русской раскладке они не срабатывают. `widgets.edit_bindings` дублирует их по коду клавиши и добавляет меню правой кнопки для всех `ttk.Entry` (класс `TEntry`) и `Text`. Отдельные биндинги копирования/вставки в полях не нужны.
- Tk на Windows не рисует символы вне BMP. Имена серверов идут через `theme.split_flag` (флаг → код страны для картинки `flags.flag`, эмодзи удаляются). Флаги — SVG из `assets/flags.zip`, их рисует сам Tk 9 (`PhotoImage` формата `svg`), все разом при первом `flag`; строка без флага получает прозрачную картинку того же размера.

## Проба задержки

Сокеты и HTTP к 127.0.0.1 (порты, API ядер, посредник sing-box) — только через `common/loopback.py`. `probe.delay_ms` — свой клиент HTTP-прокси на сокетах поверх `loopback.connect`. urllib не использовать: он учитывает `NO_PROXY` и исключения прокси Windows и может пойти мимо порта. Ответ 503 от xray = сервер недоступен.

## Тестирование без интернета

Схема: второй xray как «удалённые серверы» (inbound vless tcp/xhttp, shadowsocks на 127.0.0.1) + локальный HTTP-сервер, отвечающий 204 на `/generate_204` и отдающий подписки. GUI — через `xvfb-run` и скриншоты `import -window root`.

- curl в песочнице — только с `--noproxy ""`: в окружении `NO_PROXY=127.0.0.1…`, без флага curl обходит прокси, и тест проходит ложно.
- GUI в песочнице — в том же venv на 3.14 (см. «Команды»); `apt-get update && apt-get install imagemagick xdotool`. Эта сборка Tk без Xft: шрифты растровые, не масштабируются, символы вроде ☰ ⚙ ⟳ … не рисуются — это не баг проекта. HiDPI проверяется через `xvfb-run -s "-screen 0 1900x1200x24 -dpi 144"`. xray — `Xray-linux-64.zip` из релизов, в репозиторий не кладётся.
- Раскладку в Xvfb песочницы сменить нельзя (setxkbmap/xmodmap молча игнорируются). Нелатинскую клавишу даёт `xdotool key ctrl+Cyrillic_em`: она приходит в Tk как keysym `??` с кодом 8, а не с кодом физической V, поэтому `edit_bindings` так не проверить. `event_generate` с `keysym` тоже не подходит: keysym подменяет keycode.
- sing-box — `sing-box-<версия>-linux-amd64.tar.gz` из релизов, в репозиторий не кладётся. Если github.com закрыт, собрать из исходников через proxy.golang.org: `go mod download github.com/sagernet/sing-box@v<версия>`, скопировать каталог модуля и `go build -tags with_gvisor,with_quic,with_utls,with_clash_api,badlinkname,tfogo_checklinkname0 -ldflags "$(cat release/LDFLAGS)" ./cmd/sing-box` (нужный Go скачает `GOTOOLCHAIN=auto`).
- TUN в песочнице — в отдельном netns (`ip netns`, veth к хосту, цель — адрес вне on-link-подсети netns). Ядро песочницы без IPv6: `auto_route` падает на правилах политики IPv6 (`add rule … address family not supported`), поэтому в тесте `auto_route`/`strict_route` выключаются и маршрут к цели заводится через `tun0` вручную. `find_process`, правила и защита от петли так проверяются по-настоящему. `tests/test_router.py` работает на имитации (скрипт python с shebang, только Linux). Для GUI без sing-box — такая же имитация с Clash API (`/version`, `/connections`); `kill` приложения в песочнице её не убивает (Job Object только на Windows), перед повторным запуском остановить её, иначе порт Clash API занят.
- XHTTP без TLS (HTTP/1.1 packet-up) в песочнице не работает даже с ручным клиентским конфигом, это не баг проекта. XHTTP проверяется на реальном сервере.

## Windows-специфика

`common/winapi.py` (Job Object, трей `Shell_NotifyIconW`, mutex, тёмный заголовок, UAC) на Linux — заглушки, в песочнице не исполняется; `processes` на Linux читает `/proc`, `is_admin` — `euid == 0`. Для ctypes-функций с дескрипторами обязательно задавать `argtypes`/`restype` (64-битные HWND/HANDLE). Ссылку на WNDPROC-колбэк держать в объекте, иначе её соберёт GC.
