# CLAUDE.md

Описание для пользователя и архитектура — в README.md, правила кода — в CODESTYLE.md. Здесь правила, которые не видны из кода.

## Команды

```
python -m pytest tests                    # юнит-тесты (xray не нужен)
python run.pyw                            # запуск с консолью
python -m py_compile run.pyw *.py */*.py */*/*.py
```

Ядро для проверки конфигов: `xray run -test -format json -c stdin:` (конфиг в stdin).

## Инварианты

- Пакеты: `common` (`runtime/`, `winapi`) и `servers` не импортируют ничего из остального проекта, `engine` — только из них. Проверяет `tests/test_layers.py`.
- Слои запуска (`common/runtime/`): `process.Process` (exe: процесс и разовые команды) ← `program.Program` (управление: вывод, ожидание) ← `xray.Xray` ← `engine.core.XrayCore` / `engine.probe`. subprocess вызывается только в `common/runtime/process.py`.
- Один процесс xray на все порты. Любое изменение порта идёт через `XrayCore.set_fragment` / `remove_fragment`. Прямые вызовы API из GUI или контроллера запрещены.
- Методы `XrayCore` блокирующие (запуск ждёт API до 10 с). Из GUI их вызывают только через `Controller._ops`: однопоточный executor, изменения ядра строго по очереди.
- Схема тегов (`in-`, `px-`, `obs-`, `bl-`, `r-` + port + gen) описана в `engine/xrayconf.py`. `burstObservatory` выбирает outbounds по префиксу `obs-`: в `assets/xray.toml` он задан переменной `${obs_prefix}`, значение — только `_OBS_PREFIX`. Литерал в шаблон не писать.
- `gen` уникален на каждое применение. Повторное использование тегов ломает горячую замену: балансировщики через API не удаляются.
- Первый outbound базового конфига (`[[base.outbounds]]` в `assets/xray.toml`) — `block`. Не менять: иначе в момент смены сервера трафик уйдёт напрямую. `_load_templates` падает, если это не так.
- Шаблоны `assets/xray.toml` проходят через `_render` только сами. Данные серверов и подписок через `_render` не пускать: `${…}` в них будет воспринято как переменная.
- `Controller.core.active` — порты, реально поднятые в процессе. Удаление через API делается только для них.
- События из фоновых потоков идут в GUI только через `Controller.events` (queue). Опрос — `MainWindow._poll`: исключение в `_handle` не должно его останавливать. Исключения Tk-обработчиков идут в `MainWindow.report_callback_exception` → лог «[сбой] traceback» и тост (под pythonw stderr нет). Tk-виджеты трогает только главный поток.
- Tk 9 обязателен: `run.pyw` проверяет `tkinter.TkVersion`, используется `ttk.Entry(placeholder=…)`.
- Виджеты создаются хелперами `gui/widgets.py` (`frame`, `label`, `button`, `entry`, `switch`, `combo`, `header`, `Form`, `TextBox`, `ScrollFrame`, `popup`), а не `tk.*`/`ttk.*` напрямую. Хелпер берёт фон у родителя, контролам ttk (тема sv-ttk) подбирает стиль `theme.ttk_style(bg, base)`: ttk-виджет заливает свой прямоугольник фоном стиля, и на поверхности цвета, отличного от `BG`, без этого виден квадрат. Новую поверхность добавлять в `theme._SURFACES`.
- Тексты интерфейса (`gui/`, `run.pyw`, меню трея) — только в `gui/texts.toml`, в коде `T.раздел.ключ`. `tests/test_texts.py` проверяет, что ключи из кода есть в файле и неиспользуемых нет, поэтому к ключам обращаться только литералом `T.a.b`. Сообщения контроллера (`app.py`: ошибки портов, события `error`/`info`) остаются в `app.py`.
- Процесс DPI-aware (`winapi.dpi_aware`), Tk масштабирует только шрифты в пунктах. Все размеры в пикселях (отступы, ширины, `wraplength`, геометрия) — через `theme.px`.
- `theme.setup` снимает привязку sv-ttk `<<ThemeChanged>>` → `tk_setPalette`: в Tk 9 она перекрашивает все существующие виджеты, включая явно заданные цвета, а `<<ThemeChanged>>` шлёт и каждый `ttk::style configure`.
- Не называть методы виджетов `update`: это перекрывает `tk.Misc.update`.
- Tk привязывает Ctrl+V/C/X к латинским keysym, при русской раскладке они не срабатывают. `window._edit_bindings` дублирует их по коду клавиши и добавляет меню правой кнопки для всех `ttk.Entry` (класс `TEntry`) и `Text`. Отдельные биндинги копирования/вставки в полях не нужны.
- Tk на Windows не рисует символы вне BMP. Имена серверов идут через `theme.split_flag` (флаг → код страны, эмодзи удаляются).

## Проба задержки

`probe.delay_ms` — свой клиент HTTP-прокси на сокетах. urllib не использовать: он учитывает `NO_PROXY` и исключения прокси Windows и может пойти мимо порта. Ответ 503 от xray = сервер недоступен.

## Тестирование без интернета

Схема: второй xray как «удалённые серверы» (inbound vless tcp/xhttp, shadowsocks на 127.0.0.1) + локальный HTTP-сервер, отвечающий 204 на `/generate_204` и отдающий подписки. GUI — через `xvfb-run` и скриншоты `import -window root`.

- curl в песочнице — только с `--noproxy ""`: в окружении `NO_PROXY=127.0.0.1…`, без флага curl обходит прокси, и тест проходит ложно.
- GUI в песочнице — на Python 3.14.7 из python-build-standalone (в нём Tk 9.0.4): свежий uv (`pip install --target <dir> uv`, у предустановленного старый список версий), `uv python install 3.14`, venv с `sv-ttk`; `apt-get install imagemagick xdotool`. Эта сборка Tk без Xft: шрифты растровые, не масштабируются, символы вроде ☰ ⚙ ⟳ … не рисуются — это не баг проекта. HiDPI проверяется через `xvfb-run -s "-screen 0 1900x1200x24 -dpi 144"`. xray — `Xray-linux-64.zip` из релизов, в репозиторий не кладётся.
- Раскладку в Xvfb песочницы сменить нельзя (setxkbmap/xmodmap молча игнорируются). Нелатинскую клавишу даёт `xdotool key ctrl+Cyrillic_em`: она приходит в Tk как keysym `??` с кодом 8, а не с кодом физической V, поэтому `_edit_bindings` так не проверить. `event_generate` с `keysym` тоже не подходит: keysym подменяет keycode.
- XHTTP без TLS (HTTP/1.1 packet-up) в песочнице не работает даже с ручным клиентским конфигом, это не баг проекта. XHTTP проверяется на реальном сервере.

## Windows-специфика

`common/winapi.py` (Job Object, трей `Shell_NotifyIconW`, mutex, тёмный заголовок) на Linux — заглушки, в песочнице не исполняется. Для ctypes-функций с дескрипторами обязательно задавать `argtypes`/`restype` (64-битные HWND/HANDLE). Ссылку на WNDPROC-колбэк держать в объекте, иначе её соберёт GC.
