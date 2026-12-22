# Архитектура

В корне — точка входа `run.pyw`, пакеты и `locales/` (тексты по языкам). Пакеты зависят только от стоящих выше в таблице: `common` — ни от чего, `engine` — от `common` (внутри: `xray` и `singbox` — друг от друга нет, оба — от `status` и `backoff`, `routing` — от обоих), `app` — от `common` и `engine`, `gui` — от всего.

| Модуль | Назначение |
|---|---|
| `common/runtime/models.py` | `Executable` (путь, cwd, env), `Result` (код, stdout, stderr разовой команды) |
| `common/runtime/process.py` | `Process`: один исполняемый файл — его долгоживущий процесс (`start`, пайпы, завершение) и разовые команды (`run`) |
| `common/runtime/program.py` | `Program`: интерфейс управления `Process` — запуск/остановка, `call`, вывод в фоне и хвост лога, ожидание |
| `common/runtime/helper.py` | командная строка посредника sing-box (`--tun-helper <порт> <токен>`): разбор и запуск через UAC; запуск этой программы (`program_argv`) |
| `common/runtime/guard.py` | сторож обновления (`--update-guard`): копия программы в Program Files, блокировка сети, пока открыта консоль |
| `common/runtime/updater.py` | консоль обновления (`--update-console`): msiexec, запуск новой версии, меню при сбое; `Report` — состояние TUN новой версии для консоли |
| `common/autostart.py` | автозапуск при входе в Windows: значение в `HKCU\…\Run` |
| `common/parser/models.py` | `Server`: xray outbound из ссылки или полный xray-JSON из подписки |
| `common/parser/parse.py` | ссылки, тело подписки, xray-JSON → `Server`; распознавание URL подписки |
| `common/parser/errors.py` | `LinkError` — ошибка разбора ссылки |
| `common/certpin.py` | SHA-256 сертификата, которому система не доверяет: пин вместо удалённого в xray 26 `allowInsecure` (загрузка подписки) |
| `common/loopback.py` | соединения на 127.0.0.1: свободный/занятый порт, подключение, HTTP к локальному API, GET через порт как HTTP-прокси (`proxied_get`, urllib3), UUID пользователя хаба xray (`user_id`), канал строк JSON (`JsonLines`) |
| `common/fetch.py` | HTTP GET напрямую или через порт: тело и заголовки ответа → результат переданной фабрики; файл на диск с SHA-256 |
| `common/events.py` | `Event`: виды событий для окна (`Controller.events`) и их аргументы |
| `common/threads.py` | `ThreadPool`: именованный пул потоков, исключение задачи → `post_event(Event.ERROR, текст)` |
| `common/paths.py` | каталоги файлов программы рядом с кодом: `ROOT` (в сборке — `_internal\`), `ASSETS`, `LOCALES`, `CONFIG` (`deploy/config`: `version.txt`, `cores.toml`) |
| `common/texts.py` | тексты из `locales/<код>.toml` (`T.раздел.ключ`), выбор языка, формы числа |
| `common/applog.py` | файл лога: строки «Лога», необработанные исключения, стеки при аварийном завершении, stderr без консоли |
| `common/wfp.py` | блокировка сети фильтрами Windows Filtering Platform |
| `common/winapi.py` | ctypes: Job Object, mutex единственного экземпляра, язык интерфейса, тёмный заголовок, выбор файла, название и значок exe, права администратора, запуск через UAC, установка MSI, MachineGuid и автозапуск (реестр), процесс вне Job Object, перенаправление стандартного вывода Win32, список процессов (`NtQuerySystemInformation`) |
| `common/wintray.py` | ctypes: значок и меню в трее |
| `common/processes.py` | psutil: запущенные процессы, дерево процессов, владельцы сокетов, строка запуска |
| `engine/status.py` | `State`, `Status`: состояние процесса ядра; `CoreEvent` — виды событий ядра службе (`Ports`, `Tun`), `CoreEvents` — их отправка и текущее состояние; `PortStats` — трафик порта |
| `engine/backoff.py` | `Backoff`: паузы перед повторным запуском упавшего процесса ядра |
| `engine/exes.py` | поиск и проверка версии exe ядер |
| `engine/xray/program.py` | `Xray(Program)`: запуск с конфигом через stdin, клиент API (`xray api`, `docs/api.md`), версия |
| `engine/xray/config.py` | базовый конфиг основного процесса, вход хаба, фрагменты «порт → сервер» и их правила по пользователям хаба, переход между наборами фрагментов (`transition`), конфиг переднего процесса порта, конфиг пинга; шаблоны — `assets/xray.toml` |
| `engine/xray/core.py` | `XrayCore`: основной процесс `Xray` — серверы групп и хаб, пользователи хаба; watchdog, перезапуск, горячая перенастройка через API |
| `engine/xray/front.py` | `Fronts`: передние процессы портов групп (mixed → хаб), перезапуск закрывает соединения порта; watchdog |
| `engine/xray/probe.py` | `Pings`: задержка через порт в режиме HTTP-прокси, пакетный пинг во временном xray |
| `engine/singbox/program.py` | `SingBox(Program)`: `check` и запуск конфига из файла, клиент Clash API (`ClashApi`, `docs/api.md`), версия |
| `engine/singbox/config.py` | конфиг sing-box: TUN, DNS, слоты правил раскладки (rule-set, selector, VLESS в хаб xray) |
| `engine/singbox/layout.py` | `Layout`: слоты правил в конфиге, теги rule-set и selector, слот соединения по `chains` |
| `engine/singbox/rules.py` | условия правил в синтаксисе sing-box, проверка порта и подсети |
| `engine/singbox/match.py` | подходит ли соединение Clash API под условия правила — как проверил бы sing-box |
| `engine/singbox/rulesets.py` | `RuleSetFiles`: файлы локальных rule-set sing-box, атомарная запись |
| `engine/singbox/router.py` | `BaseRouter` — управление sing-box для `Tun`; `Router`: процесс sing-box — проверка конфига, запуск, перезапуск при сбое |
| `engine/singbox/remote.py` | посредник с правами администратора (`run.pyw --tun-helper`) и `RemoteRouter` — управление sing-box через него |
| `engine/routing/plan.py` | `Planner`: правила по приложениям (`Route`) → `Plan` — слоты раскладки с промежутками, цели; пользователи хаба xray плана; `port_rule` — правило адресов и сетей → правило портов xray (`PortRule`) |
| `engine/routing/live.py` | `LiveRules`: план в работающем sing-box — файлы и selector без перезапуска, порядок шагов перехода |
| `engine/routing/reconnect.py` | `Reconnect`: закрытие открытых соединений, путь которых по новому плану изменился |
| `app/state/models.py` | данные состояния: `Settings`, `Subscription` (с заголовками запроса: User-Agent, `x-hwid` / `x-device-os` / `x-ver-os` / `x-device-model`, только ASCII), `device_hwid` — HWID компьютера для новой подписки, `Group` (порт, закреплённые серверы, свободный, рабочий; `auto_port` — группа под приложения) и ссылка на сервер `Ref`, `Rule` (действие — группа), `View` — вид окна (dataclass, в JSON через `asdict`, из JSON — `from_dict`) |
| `app/state/catalog.py` | `Catalog`: подписки (со временем последней загрузки) и их серверы (id → сервер по источникам); сервер по ссылке группы, рабочий сервер группы, сопоставление ссылок из архива |
| `app/state/groups.py`, `app/state/rules.py` | `GroupList`, `RuleList`: списки групп и правил — поиск, соседняя группа, правила группы, правило и привязка приложения, два вида правил и их порядок |
| `app/state/archive.py` | архив настроек (zip): части → файлы JSON, чтение с пропуском повреждённых записей, загрузка подписок (добавить или заменить) и групп с переводом ссылок на подписки по URL |
| `app/state/store.py` | `Store`: коллекции состояния и `state.json` каталога состояния (Windows — `xray_config` рядом с exe сборки или в текущем каталоге, Linux — `$XDG_CONFIG_HOME/xray_config`; там же каталог `sing-box`), с версией формата; настройки, вид окна, свёрнутые разделы, выбранная группа, известные приложения; группа сервера, удаление подписки и группы, групп под приложения без правил |
| `app/services/ports.py` | `Ports`: порты групп → фрагменты для `XrayCore` и передние процессы (`Fronts`), пользователи хаба, состояние ядра и портов |
| `app/services/routing.py` | `Routing`: правила и группы → план (`Planner`) → пользователи хаба в xray (`Ports`) и sing-box (`Tun`); правило соединения и цели правил для GUI |
| `app/services/children.py` | `Children`: потомки приложений правил по дереву процессов → имена их exe в условиях правила предка; потомок или совпадение по имени у процессов соединений (`origins`) |
| `app/services/tun.py` | `Tun`: процесс sing-box (`Router` или `RemoteRouter`), его конфиг и план в нём (`LiveRules`), конфликтующие программы |
| `app/services/loader.py` | `Loader`: загрузка подписок, добавление серверов по ссылке, отказ панели по HWID, пин самоподписанных сертификатов |
| `app/services/updates.py` | `Updates`: последний релиз GitHub, MSI языка установки со сверкой SHA-256, команда установки |
| `app/services/conns.py` | соединения, суммарная скорость и скорость каждого соединения через Clash API; процесс соединения (PID, строка запуска; родитель и предки — пока действует наследование) |
| `app/actions/changes.py` | `Changes`: после изменения состояния — сохранить, событие для GUI, синхронизация ядра |
| `app/actions/subs.py` | `Subscriptions`: добавление, правка, удаление и загрузка подписок, добавление сервера по ссылке и его удаление |
| `app/actions/groups.py` | `Groups`: клик по серверу и свободный слот (`FreeChange` — «Вернуть»), закрепление, замок, порт, включение, выбор группы; новая группа сервера (`server_group`), свободный порт (`free_port`) |
| `app/actions/apps.py` | `Apps`: перенос приложений между группами и в группу сервера, удаление правила приложения и отмена (`MoveChange` — «Вернуть») |
| `app/actions/rules.py` | `Rules`: правила маршрутизации, привязка приложения к группе и отвязка |
| `app/actions/backup.py` | `Backup`: снимок частей для архива, загрузка частей из архива |
| `app/actions/probe.py` | `Probe`: пинг серверов и группы, «Выбрать самый быстрый» |
| `app/controller.py` | `Controller` — оркестр: службы и команды по областям (`ctrl.subs`, `ctrl.groups`, `ctrl.apps`, `ctrl.rules`, `ctrl.probe`, `ctrl.backup`), ядро и маршрутизация по состоянию, настройки, события для GUI |
| `gui/` | интерфейс на Slint, подробнее ниже |

### GUI

Разметка — `ui/*.slint`, логика — Python (глобалы разметки: `Servers`, `Groups`, `Rules`, `Conns`, `Log`, `Prefs`, `About`, `Dialogs`, `Status`, `Menu`, `Side`). `kit/` — основа, от остального `gui` не зависит; `pages/` — страницы; в корне `gui/` — окно и общее для страниц. Правила — `docs/gui.md`.

| Модуль | Назначение |
|---|---|
| `window.py` | `MainWindow`: цикл событий, навигация, строка состояния, события контроллера → обработчики `_on_<kind>`, тосты, трей |
| `menu_layer.py` | `MenuLayer`: меню окна — список пунктов, шапка (`MainWindow.menu`) |
| `side.py` | `SideList`: боковой список у пункта меню, строки диалога или кнопки (`MainWindow.side`) |
| `dialogs/layer.py` | `Dialogs`: слой диалогов (открыт один, «OK», Esc), подписка, подтверждение; вход в остальные диалоги |
| `dialogs/rule.py`, `dialogs/target.py`, `dialogs/info.py` | диалоги правила, цели правила («Через», «Действие» окна правила), «Сведения» |
| `dialogs/backup.py` | диалог архива настроек: части, файл, запись и чтение в пуле окна, тост о загрузке |
| `dialogs/servers.py`, `dialogs/picker.py` | панель серверов в боковом списке («Новая группа…», «Выбрать VPN», выбор сервера группы), выбор запущенного приложения |
| `rows.py` | пункты меню и списков: сервер, группа, «Новая группа…»; цель правила (`rule_choice`) |
| `procs.py` | процессы для выбора приложения («Из запущенных…» в окне правила): без системных, название и значок exe |
| `present.py` | состояние контроллера → текст и тон цвета (статус группы, ядра, sing-box, цель правила, название подписки, скорость приложений) |
| `tray.py` | меню значка в трее: приложения и куда их перевести |
| `pages/servers.py` | `ServersPage`: поиск, группировка и сортировка, разделы и строки серверов одним списком, метки выбранной группы, меню сервера и подписки |
| `pages/groups/panel.py` | `GroupsPanel`: плашка «все группы», список карточек, общие колбэки (меню, питание, адрес, раскрытие) |
| `pages/groups/counters.py` | `Counters`: время работы групп и плашки, объём трафика групп и общий (с запуска или сброса) |
| `pages/groups/cards.py` | `Cards`: карточки обычных групп (закреплённые и свободный, замок, трафик, приложения), меню сервера карточки |
| `pages/groups/menu.py` | `GroupMenu`: меню группы (шапка, «Копировать адрес», порядок, приложения) |
| `pages/groups/apps.py` | `Apps`: приложения групп — меню (корзина — «Убрать правило»), перенос (меню, перетаскивание, режим выбора), добавление — окно правила |
| `pages/groups/edit.py`, `pages/groups/shared.py` | правка порта и имени в карточке; общее для карточек, меню и списка серверов (адрес порта, поля приложений карточки, пункты групп «Переместить в группу» и стрелки сервера, тосты с «Вернуть») |
| `pages/rules.py` | `RulesPage`: страницы «Правила» (приложения, «Все остальные») и «Адреса и сети» — цели и скорость правил, поиск, маршрутизация и «Если прокси не работает», фильтр по группе |
| `pages/connections.py` | `ConnectionsPage`: соединения sing-box из Clash API разделами по приложениям |
| `pages/settings.py`, `pages/log.py`, `pages/about.py` | страницы «Настройки», «Лог», «О программе» |
| `pages/universe.py` | мини-вселенная «О программе»: орбиты, слияние и дробление тел |
| `ui/app.slint` | главное окно: навигация, страницы, строка состояния, тост, меню, подсказка, слой диалогов |
| `ui/theme.slint` | палитра (`Theme`, тон → цвет), общие элементы: значок, кнопка-значок, переключатель, выбор варианта, кнопка питания, плашка состояния; глобал подсказки |
| `ui/list.slint` | список пунктов (`ItemList`: поиск, строки `ListRow`, плашка) и глобал меню — общие у меню, панели серверов, «Через» и выбора приложения |
| `ui/servers.slint`, `ui/groups.slint`, `ui/rules.slint`, `ui/conns.slint`, `ui/pages.slint`, `ui/dialogs.slint` | разметка страниц и диалогов |
| `ui/icons/` | значки: SVG-контуры 24×24, цвет задаёт разметка |
| `kit/ui.py` | компиляция разметки (с глобалом текстов `T`), модель строк `Rows` (интерфейс узнаёт только об изменённых строках), пакет обновлений за такт `Batch` |
| `kit/theme.py` | тона цветов, форматирование, флаг из имени сервера |
| `kit/menu.py` | пункты списков (`Item`, `Label`, `Fold`), шапка меню `MenuHead`, `ItemList` — пункты → строки `ListRow`, действие по id строки, поиск, высота |
| `kit/flags.py` | флаг страны из `assets/flags.zip` (SVG [flag-icons](https://github.com/lipis/flag-icons), MIT) |

