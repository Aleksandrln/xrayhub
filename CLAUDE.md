# CLAUDE.md

Описание для GitHub — README.md, руководство пользователя — `docs/usage.md`, пакеты и модули — `docs/architecture.md`, правила кода — CODESTYLE.md. Здесь и в остальных `docs/` — правила, которые не видны из кода; каждый факт — в одном документе, в остальных — ссылка на него.

## Документация по областям

Перед изменениями прочитать:
- `docs/engine.md` — `engine/`, `common/runtime/`, `app/services/`, `assets/xray.toml`: почему xray и sing-box устроены так, DNS, IPv6, проба задержки.
- `docs/api.md` — `engine/xray/program.py`, `engine/xray/core.py`, `engine/singbox/`, `engine/routing/`: команды API xray, запуск роутера, посредник с правами администратора; что делает каждая правка группы или правила.
- `docs/router.md` — `router/`: sb-router на Go (sing-box с выбором маршрута XrayHub), правила, предки процессов, команды и события.
- `docs/state.md` — `app/state/`, `app/actions/`, формат state.json: группы, группы под приложения, правила, архив настроек.
- `docs/gui.md` — `gui/`, `locales/`, `common/texts.py`: Slint, перерисовка, меню и диалоги, тексты и языки, оформление.
- `docs/windows.md` — `common/winapi.py`, `common/autostart.py`, `common/wintray.py`, `common/winpopup.py`, `common/processes.py`, `common/applog.py`, `common/wfp.py`, `common/runtime/guard.py`, `common/runtime/updater.py`, `gui/tray.py`, `gui/notice.py`, `deploy/`: сборка exe и MSI, версия, файл лога, обновление с блокировкой сети.
- `docs/testing.md` — перед проверкой в песочнице: второй xray, sing-box, GUI в Xvfb.

`docs/features/` — замыслы для будущих версий, кодом не подтверждены; текущее устройство — в документах выше.

## Команды

Python — всегда 3.15+, в том числе для тестов и `py_compile`: `lazy import` (3.15) и синтаксис 3.12+ (`def f[T]`, `type X = …`) допустимы. Системный python песочницы старше — окружение: свежий uv (`pip install --target <dir> uv`, у предустановленного старый список версий), `uv python install 3.15`, venv с `pytest` и пакетами из `requirements.txt` (`slint`, `psutil`; для Python старше 3.12 pip находит только старую 1.9). Колесу slint на Linux нужны системные библиотеки: `apt-get install libinput10 libxkbcommon0 libxkbcommon-x11-0 libfontconfig1 libgbm1 libgl1 libegl1`.

```
python -m pytest tests                    # юнит-тесты (xray не нужен)
python run.pyw                            # запуск с консолью
python -m py_compile run.pyw */*.py */*/*.py */*/*/*.py
cd router && go vet -tags with_gvisor . && go test -race -tags with_gvisor .   # Go 1.25+; vet — и с GOOS=windows
```

## Слои

- Пакеты: `common` не импортирует ничего из остального проекта, `engine` — только из `common`, `app` — из `common` и `engine`, `gui.kit` — только из себя и `common`. Внутри `app`: `state` — данные, `services` — службы над `state`, `actions` — команды над `state` и `services`, `controller` собирает всё. Проверяет `tests/test_layers.py`.
- `Controller` — оркестр: создаёт службы (`app/services/`: `Ports`, `Tun`, `Routing`, `Connections`, `Loader`, `Updates`, `HealthCheck`; `probe.Pings`) и команды GUI по областям (`app/actions/`: `ctrl.subs`, `ctrl.groups`, `ctrl.apps`, `ctrl.rules`, `ctrl.probe`, `ctrl.backup`), приводит ядро и маршрутизацию к состоянию `store` (`sync`). Команда меняет `store` и сообщает об этом через `Changes`: `groups()` — сохранить, событие `groups`, `sync`; `rules()` — ещё удалить группы с `auto_port` без правил и событие `rules`.
- Фоновые задачи — только через `common.threads.ThreadPool`, у каждой службы свой пул: `ops` (контроллер: порты, затем маршрутизация), `tun` (`Tun`), `net` (подписки), `ping` (`Pings` — сам `ThreadPool`; запросы через порты — его общий пул `ping-port`), `health` (`HealthCheck`), `conns`, `save` (отложенная запись state.json), `update` (`Updates`), у окна — `gui` (`MainWindow.background`) и `pick` (диалоги выбора файла). Новые `ThreadPoolExecutor` и `threading.Thread` на каждый вызов не создаются: потоки — только пулы и по одному на объект (чтение вывода процесса, watchdog ядра, роутера и передних процессов, трей). Однопоточный пул выполняет задачи строго по очереди. Исключение задачи — событие `error`. Тип `post_event` у служб и команд — `controller.PostEvent`, импорт под `TYPE_CHECKING`: контроллер импортирует их, обычный импорт дал бы цикл.
- События из фоновых потоков идут в GUI только через `Controller.events`, см. `docs/gui.md`, «Потоки».
- Изменения из интерфейса сохраняются отложенно: `Changes.save` → `Controller._save_soon`, запись через 0,5 с в пуле `save`, щелчки подряд — одна запись; `close` пишет сразу. `Store.save` вызывается из фоновых потоков (загрузка подписок, `save`): снимок и запись — под блокировкой, коллекции перед обходом копируются целиком.
- Тексты для пользователя во всех пакетах, включая ошибки и лог, — только `common.texts.T`, см. `docs/gui.md`, «Тексты и языки».
- Сокеты и HTTP к 127.0.0.1 (порты, API xray, посредник роутера) — только через `common/loopback.py`. urllib не использовать: он учитывает `NO_PROXY` и исключения прокси Windows и может пойти мимо порта. Запросы в интернет через порт группы — `loopback.proxied_get` (urllib3: окружение и системный прокси не читает) или `port` у `common.fetch`.
