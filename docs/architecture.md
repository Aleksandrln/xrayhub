# Архитектура

В корне — точка входа `run.pyw`, пакеты и `locales/` (тексты по языкам). `common` ни от чего не зависит, `engine` — от `common`, `app` — от `common` и `engine`, `gui` — от всего; подробности — CLAUDE.md, «Слои». Здесь — где что искать; устройство модуля — в его docstring.

## common — общее, без знания о проекте

| Модуль | Назначение |
|---|---|
| `runtime/process.py`, `runtime/program.py`, `runtime/models.py` | запуск внешних программ: `Process` (exe, пайпы, разовые команды) ← `Program` (вывод, ответы, ожидание) |
| `runtime/helper.py` | командная строка посредника роутера (`--tun-helper`) и запуск этой программы (`program_argv`) |
| `runtime/guard.py`, `runtime/updater.py`, `wfp.py` | обновление с блокировкой сети: сторож, консоль, фильтры WFP |
| `parser/` | ссылки, тело подписки, xray-JSON → `Server`; ошибка разбора — `LinkError` |
| `certpin.py` | пин самоподписанного сертификата вместо `allowInsecure` |
| `loopback.py` | всё общение с 127.0.0.1: порты, GET через порт, UUID пользователя хаба, канал строк JSON |
| `fetch.py` | HTTP GET: системный прокси, напрямую, через порт; файл с SHA-256 |
| `events.py`, `threads.py` | виды событий для окна; `ThreadPool` |
| `paths.py`, `texts.py`, `applog.py` | каталоги файлов программы, тексты и язык, файл лога |
| `winapi.py`, `wintray.py`, `winpopup.py`, `autostart.py`, `processes.py` | WinAPI через ctypes, трей, окно-уведомление, автозапуск, процессы (psutil) |

## engine — ядра

| Модуль | Назначение |
|---|---|
| `status.py`, `backoff.py`, `exes.py` | состояние и события ядра, трафик групп; паузы перезапуска; поиск и версия exe |
| `xray/program.py` | `Xray`: запуск, клиент API (`docs/api.md`) |
| `xray/config.py` | конфиги основного, переднего и пингового процессов, фрагменты «группа → сервер», переход между наборами (`transition`); шаблоны — `assets/xray.toml` |
| `xray/core.py` | `XrayCore`: основной процесс — серверы групп и хаб, watchdog, перенастройка на лету |
| `xray/front.py` | `Fronts`: передние процессы портов групп |
| `xray/probe.py` | `Pings`: задержка через порт и во временном xray |
| `singbox/program.py`, `singbox/config.py` | `SingBox`: запуск `sb-router`, команды и ответы; конфиг (TUN, DNS) |
| `singbox/router.py`, `singbox/remote.py` | управление роутером: `Router` — напрямую, `RemoteRouter` — через посредника с правами администратора |
| `singbox/rules.py` | проверка портов и подсетей в условиях правил |
| `routing/plan.py` | правила и группы → состояние роутера (`router_state`) и правила портов xray (`port_rule`) |

## app — состояние и команды

| Модуль | Назначение |
|---|---|
| `controller.py` | `Controller`: создаёт службы и команды, приводит ядро и маршрутизацию к состоянию, события для GUI |
| `state/models.py` | данные: `Settings`, `Subscription`, `Group`, `Ref`, `Rule`, `View` |
| `state/catalog.py`, `state/groups.py`, `state/rules.py` | подписки и серверы; списки групп и правил |
| `state/store.py`, `state/archive.py` | `state.json` и операции над несколькими коллекциями; архив настроек |
| `state/upgrade.py` | временные переводы данных, сохранённых прежними версиями |
| `services/ports.py` | `Ports`: группы → серверы в `XrayCore` и передние процессы |
| `services/routing.py`, `services/tun.py` | `Routing`: правила → xray и роутер; `Tun`: роутер, конфликтующие программы |
| `services/health.py` | `HealthCheck`: отвечают ли рабочие серверы групп |
| `services/loader.py`, `services/updates.py`, `services/conns.py` | загрузка подписок; обновление программы; соединения роутера |
| `actions/changes.py` | `Changes`: после правки — сохранить, событие, синхронизация ядра |
| `actions/subs.py`, `groups.py`, `apps.py`, `rules.py`, `probe.py`, `backup.py` | команды GUI по областям (`ctrl.subs`, `ctrl.groups`…) |

## gui — интерфейс на Slint

Разметка — `ui/`, логика — Python. `kit/` от остального `gui` не зависит, `pages/` — страницы, в корне — окно и общее для страниц. Правила — `docs/gui.md`.

| Модуль | Назначение |
|---|---|
| `window.py` | `MainWindow`: цикл событий, навигация, строка состояния, обработчики событий `_on_<вид>`, тосты |
| `menu_layer.py`, `side.py`, `tray.py`, `notice.py` | меню окна; боковой список; меню трея; сообщения о неотвечающих группах: тост и уведомление в углу экрана |
| `dialogs/layer.py` | `Dialogs`: слой диалогов, подписка, подтверждение |
| `dialogs/rule.py`, `target.py`, `info.py`, `backup.py`, `servers.py`, `picker.py` | правило, цель правила, «Сведения», архив, выбор сервера, выбор запущенного приложения |
| `rows.py`, `present.py`, `procs.py` | пункты меню и списков; состояние → текст и тон цвета; процессы для выбора приложения |
| `pages/servers.py` | список серверов |
| `pages/groups/` | панель групп (`panel`), карточки (`cards`), меню (`menu`), приложения (`apps`), правка порта и имени (`edit`), трафик и время (`counters`), общее (`shared`) |
| `pages/rules.py`, `connections.py`, `settings.py`, `log.py`, `about.py` | остальные страницы; `universe.py` — физика мини-вселенной «О программе» |
| `kit/ui.py` | компиляция разметки, модель строк `Rows`, пакет обновлений `Batch` |
| `kit/theme.py`, `kit/menu.py`, `kit/flags.py` | тона и форматирование; списки пунктов (`ItemList`); флаги из `assets/flags.zip` |
| `ui/app.slint`, `ui/toast.slint`, `ui/down.slint` | окно; тосты; сообщение о неотвечающих группах |
| `ui/kit/` | палитра (`theme`), значки, метки, тексты и линии (`basic`), подсказки, правый щелчок и Esc (`hints`), кнопки (`buttons`), поля ввода (`inputs`), прокрутка (`scroll`), список пунктов (`list`), меню и боковой список (`menu`) |
| `ui/pages/` | страницы — как в `pages/`; панель групп — `ui/pages/groups/`: структуры и глобал `Groups` (`data`), панель (`panel`), карточка (`card`), её серверы (`slots`) и приложения (`apps`), чип приложения (`chip`), перетаскивание (`drop`), правка порта и имени (`edit`), трафик (`counters`) |
| `ui/dialogs/` | глобал `Dialogs` (`data`), рамки, поля и кнопки (`frame`), слой и подтверждение (`layer`), диалоги — как в `dialogs/`; подписка — `subscription` |

Структуры и глобал, нужные нескольким файлам области, — в её `data.slint`: импорт по кругу Slint не компилирует.

## router — sb-router на Go

Отдельный процесс, `docs/router.md`.

| Файл | Назначение |
|---|---|
| `main.go`, `registry.go`, `platform.go` | команды и события; части sing-box, доступные конфигу; поиск программы соединения |
| `router.go`, `rules.go`, `conns.go` | передача соединения и команда `apply`; выбор правила; открытые соединения |
| `tree.go`, `wait.go`, `proc_windows.go`, `proc_linux.go` | процессы и предки; ожидание событий о запуске; источники для Windows и Linux |
| `ping.go`, `groupping.go`, `echo.go` | маршрут ping; замер через группу; пакеты ICMP |
