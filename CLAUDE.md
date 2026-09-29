# CLAUDE.md

Описание для пользователя и архитектура — в README.md, правила кода — в CODESTYLE.md. Здесь правила, которые не видны из кода.

## Команды

```
python -m pytest tests                    # юнит-тесты (xray не нужен)
python -m xrayhub                         # запуск с консолью
python -m py_compile xrayhub/*.py xrayhub/*/*.py xrayhub/*/*/*.py
```

Ядро для проверки конфигов: `xray run -test -format json -c stdin:` (конфиг в stdin).

## Инварианты

- Пакеты: `common` (`runtime/`, `winapi`) и `servers` не импортируют ничего из остального пакета, `engine` — только из них. Проверяет `tests/test_layers.py`.
- Слои запуска (`common/runtime/`): `process.Process` (exe: процесс и разовые команды) ← `program.Program` (управление: вывод, ожидание) ← `xray.Xray` ← `engine.core.XrayCore` / `engine.probe`. subprocess вызывается только в `common/runtime/process.py`.
- Один процесс xray на все порты. Любое изменение порта идёт через `XrayCore.set_fragment` / `remove_fragment`. Прямые вызовы API из GUI или контроллера запрещены.
- Методы `XrayCore` блокирующие (запуск ждёт API до 10 с). Из GUI их вызывают только через `Controller._ops`: однопоточный executor, изменения ядра строго по очереди.
- Схема тегов (`in-`, `px-`, `obs-`, `bl-`, `r-` + port + gen) описана в `engine/xrayconf.py`. `burstObservatory` выбирает outbounds по префиксу `obs-`: в `assets/xray.toml` он задан переменной `${obs_prefix}`, значение — только `_OBS_PREFIX`. Литерал в шаблон не писать.
- `gen` уникален на каждое применение. Повторное использование тегов ломает горячую замену: балансировщики через API не удаляются.
- Первый outbound базового конфига (`[[base.outbounds]]` в `assets/xray.toml`) — `block`. Не менять: иначе в момент смены сервера трафик уйдёт напрямую. `_load_templates` падает, если это не так.
- Шаблоны `assets/xray.toml` проходят через `_render` только сами. Данные серверов и подписок через `_render` не пускать: `${…}` в них будет воспринято как переменная.
- `Controller.core.active` — порты, реально поднятые в процессе. Удаление через API делается только для них.
- События из фоновых потоков идут в GUI только через `Controller.events` (queue). Опрос — `MainWindow._poll`: исключение в `_handle` не должно его останавливать. Исключения Tk-обработчиков идут в `MainWindow.report_callback_exception` → лог «[сбой] traceback» и тост (под pythonw stderr нет). Tk-виджеты трогает только главный поток.
- Строки списков — plain `tk.Frame`/`tk.Label` (CTk-виджет = canvas, сотни строк тормозят). CTk — только для контролов.
- Не называть методы виджетов `update`: это перекрывает `tk.Misc.update`.
- Tk привязывает Ctrl+V/C/X к латинским keysym, при русской раскладке они не срабатывают. `window._edit_bindings` дублирует их по коду клавиши и добавляет меню правой кнопки для всех Entry/Text. Отдельные биндинги копирования/вставки в полях не нужны.
- Tk на Windows не рисует символы вне BMP. Имена серверов идут через `theme.split_flag` (флаг → код страны, эмодзи удаляются).

## Проба задержки

`probe.delay_ms` — свой клиент HTTP-прокси на сокетах. urllib не использовать: он учитывает `NO_PROXY` и исключения прокси Windows и может пойти мимо порта. Ответ 503 от xray = сервер недоступен.

## Тестирование без интернета

Схема: второй xray как «удалённые серверы» (inbound vless tcp/xhttp, shadowsocks на 127.0.0.1) + локальный HTTP-сервер, отвечающий 204 на `/generate_204` и отдающий подписки. GUI — через `xvfb-run` и скриншоты `import -window root`.

- curl в песочнице — только с `--noproxy ""`: в окружении `NO_PROXY=127.0.0.1…`, без флага curl обходит прокси, и тест проходит ложно.
- В песочнице у `/usr/local/bin/python3` нет tkinter: GUI запускать через `/usr/bin/python3.12` (нужны `pip install --break-system-packages customtkinter` и `apt-get install imagemagick`). xray — `Xray-linux-64.zip` из релизов, в репозиторий не кладётся.
- Раскладку в Xvfb песочницы сменить нельзя (setxkbmap/xmodmap молча игнорируются). Нелатинскую клавишу даёт `xdotool key ctrl+Cyrillic_em`: она приходит в Tk как keysym `??` с кодом 8.
- XHTTP без TLS (HTTP/1.1 packet-up) в песочнице не работает даже с ручным клиентским конфигом, это не баг проекта. XHTTP проверяется на реальном сервере.

## Windows-специфика

`common/winapi.py` (Job Object, трей `Shell_NotifyIconW`, mutex, тёмный заголовок) на Linux — заглушки, в песочнице не исполняется. Для ctypes-функций с дескрипторами обязательно задавать `argtypes`/`restype` (64-битные HWND/HANDLE). Ссылку на WNDPROC-колбэк держать в объекте, иначе её соберёт GC.
