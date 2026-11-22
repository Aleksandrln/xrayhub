# XrayHub

Клиент [Xray](https://github.com/XTLS/Xray-core) для Windows, который держит несколько подписок и серверов одновременно: каждая группа серверов работает на своём локальном порту (SOCKS5 и HTTP на одном порту). Трафик отдельных приложений можно направить в эти порты без настройки прокси в самих приложениях — через TUN [sing-box](https://github.com/SagerNet/sing-box), как в Proxifier.

## Возможности

- **Подписки** — ссылки и xray-JSON, `happ://add/…`, User-Agent и HWID для панелей с лимитом устройств.
- **Группы** — порт привязан к группе, а не к серверу: закреплённые серверы из любых подписок и один свободный, работает один из них. Включение, порт, замок, трафик и время работы — на карточке группы.
- **Пинг** через порт группы или временный xray, «Выбрать самый быстрый».
- **Маршрутизация по приложениям**: правила по exe, доменам, IP и портам → группа, «Напрямую» или «Блокировать». Правила применяются на лету, без перезапуска ядер.
- **Соединения** — активные соединения по приложениям: куда идут, по какому правилу, трафик; правило прямо из соединения.
- **Трей** — быстрый перевод приложения в другую группу.
- **Архив настроек** — подписки, группы и правила в zip.
- Интерфейс на русском и английском.

## Установка

Windows 10/11 x64. Установщик MSI — в [Releases](https://github.com/AleksandrLn/XrayHub/releases): ставится для текущего пользователя, без прав администратора, по умолчанию в `%LocalAppData%\Programs\XrayHub\`. Ядра xray и sing-box уже внутри (`bin\`). Новая версия ставится поверх старой, настройки сохраняются.

Настройки — в `xray_config\`, лог — в `log\xrayhub.log` рядом с `XrayHub.exe`.

## Быстрый старт

1. **+ Подписка** — URL подписки.
2. **+ Группа**, затем клик по серверу в списке — он становится рабочим сервером группы.
3. Кнопка питания на карточке включает порт группы: `socks5://127.0.0.1:<порт>` (копируется щелчком по адресу).
4. Для маршрутизации по приложениям — страница «Правила»: правило с exe и группой, переключатель «Маршрутизация».

Подробно — [руководство](docs/usage.md).

## Маршрутизация по приложениям

```
приложения ──► TUN (sing-box) ──► правило ──► хаб xray ──► порт группы ──► сервер
                                          ├──► direct
                                          └──► reject
```

- TUN требует прав администратора, XrayHub — нет: через UAC запрашивается только посредник sing-box, один раз за сеанс.
- Proxifier, Happ, Hiddify и другой sing-box в режиме TUN мешают перехвату — XrayHub предупреждает о них на странице «Правила».
- DNS — FakeIP: домен резолвит сервер прокси, маршрут DNS следует за приложением.

## Запуск из исходников

Python 3.15+.

```
pip install -r requirements.txt
pythonw run.pyw              # без консоли
python run.pyw               # с консолью
pythonw run.pyw --minimized  # сразу в трей
```

Ядра версий из [`deploy/config/cores.toml`](deploy/config/cores.toml) (с ними XrayHub проверен): `xray.exe` с `geoip.dat` и `geosite.dat` из [Xray-core releases](https://github.com/XTLS/Xray-core/releases) (`Xray-windows-64.zip`) и `sing-box.exe` из [sing-box releases](https://github.com/SagerNet/sing-box/releases) (`windows-amd64`) — в `core\` рядом с `run.pyw`. Другой путь задаётся в «Настройках».

Тесты — `python -m pytest tests`.

## Сборка

```
pip install -r requirements-build.txt
deploy\run_build.bat              # exe → deploy\dist\XrayHub\
deploy\run_build_msi.bat          # MSI всех языков → deploy\dist\XrayHub-<версия>-<культура>.msi
```

Окружение WiX, установщик и выпуск — [docs/windows.md](docs/windows.md).

## Документация

| | |
|---|---|
| [docs/usage.md](docs/usage.md) | руководство пользователя |
| [docs/architecture.md](docs/architecture.md) | пакеты и модули |
| [docs/engine.md](docs/engine.md) | xray, sing-box, схема маршрутизации |
| [docs/state.md](docs/state.md) | группы, правила, форматы `state.json` и архива |
| [docs/gui.md](docs/gui.md) | интерфейс на Slint |
| [docs/windows.md](docs/windows.md) | WinAPI, лог, сборка, MSI, выпуск |
| [docs/testing.md](docs/testing.md) | проверка в песочнице |
| [CODESTYLE.md](CODESTYLE.md) | правила кода |

## Лицензия

XrayHub — свободная программа под [GNU GPL v3 или более поздней версии](LICENSE) (GPL-3.0-or-later), Copyright (C) 2026 AleksandrLn. Её можно распространять и изменять на условиях GPL, без каких-либо гарантий; распространяющий сборку обязан дать к ней исходный код.

- [Slint](https://slint.dev/) — по своей GPLv3 или Royalty-free лицензии; для второй виджет `AboutSlint` на странице «О программе» обязателен.
- Ядра xray (MPL-2.0) и sing-box (GPL-3.0-or-later) в сборке — отдельные программы без изменений: их лицензии и ссылки на исходники — в `bin\`, `bin\THIRD-PARTY.txt`.
- [psutil](https://github.com/giampaolo/psutil) — BSD-3-Clause, [urllib3](https://github.com/urllib3/urllib3) — MIT, загрузчик PyInstaller — GPL с исключением для собранных программ, флаги [flag-icons](https://github.com/lipis/flag-icons) — MIT.
