<p align="center">
  <img src="docs/images/logo.png" width="96" alt="XrayHub">
</p>

<h1 align="center">XrayHub</h1>

<p align="center">
  <b>Отдельный VPN для каждого приложения</b><br>
  Клиент <a href="https://github.com/XTLS/Xray-core">Xray</a> для Windows: несколько подписок и серверов одновременно, у каждой группы — свой локальный порт
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white" alt="Windows 10 | 11">
  <img src="https://img.shields.io/badge/Python-3.15-3776AB?logo=python&logoColor=white" alt="Python 3.15">
  <img src="https://img.shields.io/badge/UI-Slint-2379F4" alt="Slint">
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-blue" alt="GPL-3.0-or-later">
</p>

<p align="center">
  <img src="docs/images/routing-idea.png" width="820" alt="Приложения → правила XrayHub → группы → VPN-серверы">
</p>

Каждая группа серверов работает на своём порту (SOCKS5 и HTTP на одном порту). Программам с настройкой прокси достаточно указать порт группы, а трафик остальных XrayHub сам разводит по группам через TUN [sing-box](https://github.com/SagerNet/sing-box) — как Proxifier, но без отдельного VPN-клиента на каждый маршрут.

<p align="center">
  <img src="docs/images/main-window.png" width="900" alt="Главное окно: серверы подписок, группы, приложения групп">
</p>

## ✨ Возможности

|                                     |                                                                                                                                                                                           |
|-------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| 📥 **Подписки**                     | ссылки и xray-JSON, `happ://add/…`, User-Agent и HWID для панелей с лимитом устройств                                                                                                     |
| 🗂 **Группы**                       | порт привязан к группе, а не к серверу: закреплённые серверы из любых подписок и один свободный, работает один из них. Включение, порт, замок, трафик и время работы — на карточке группы |
| ⚡ **Пинг**                         | через порт группы или временный xray, «Выбрать самый быстрый»                                                                                                                             |
| 🔀 **Маршрутизация по приложениям** | правила по exe, доменам, IP и портам → группа, «Напрямую» или «Блокировать». Применяются на лету, без перезапуска ядер                                                                    |
| 🔌 **Соединения**                   | активные соединения по приложениям: куда идут, по какому правилу, трафик; правило прямо из соединения                                                                                     |
| 🖱 **Трей**                         | быстрый перевод приложения в другую группу                                                                                                                                                |
| 💾 **Архив настроек**               | подписки, группы и правила в zip                                                                                                                                                          |
| 🌐 **Языки**                        | русский и английский                                                                                                                                                                      |

<table>
  <tr>
    <td width="42%" align="center">
      <img src="docs/images/group-card.png" alt="Карточка группы"><br>
      <sub>Группа: порт, серверы, приложения. Замок защищает от случайной смены сервера</sub>
    </td>
    <td width="58%" align="center">
      <img src="docs/images/switch-server.png" alt="Выбор группы для сервера"><br>
      <sub>Смена сервера группы: открытые соединения группы закрываются, остальные группы не трогаются</sub>
    </td>
  </tr>
</table>

## 📦 Установка

Windows 10/11 x64. Установщик MSI — в [Releases](https://github.com/AleksandrLn/XrayHub/releases): ставится для текущего
пользователя, без прав администратора, по умолчанию в `%LocalAppData%\Programs\XrayHub\`. Ядра xray и sing-box уже
внутри (`bin\`). Новая версия ставится поверх старой, настройки сохраняются.

Настройки — в `xray_config\`, лог — в `log\xrayhub.log` рядом с `XrayHub.exe`.

## 🧭 Как это устроено

```mermaid
flowchart LR
    P["Программа с прокси"] --> F["Порт группы<br/>передний xray"]
    A["Приложение"] --> T["TUN sing-box<br/>правило"]
    F --> H(["Хаб основного xray"])
    T --> H
    T --> D["Напрямую"]
    T --> B["Блок"]
    H --> S1["VPN-сервер группы 1"]
    H --> S2["VPN-сервер группы 2"]
```

- TUN требует прав администратора, XrayHub — нет: через UAC запрашивается только посредник sing-box, один раз за сеанс.
- Proxifier, Happ, Hiddify и другой sing-box в режиме TUN мешают перехвату — XrayHub предупреждает о них на страницах
  правил.
- DNS — FakeIP: домен резолвит сервер прокси, маршрут DNS следует за приложением.

Подробно — [docs/engine.md](docs/engine.md).

## 🛠 Разработка

<details>
<summary><b>Запуск из исходников</b></summary>

Python 3.15+.

```
pip install -r requirements.txt
pythonw run.pyw              # без консоли
python run.pyw               # с консолью
pythonw run.pyw --minimized  # сразу в трей
```

Ядра версий из [`deploy/config/cores.toml`](deploy/config/cores.toml) (с ними XrayHub проверен): `xray.exe` с
`geoip.dat` и `geosite.dat` из [Xray-core releases](https://github.com/XTLS/Xray-core/releases) (`Xray-windows-64.zip`)
и `sing-box.exe` из [sing-box releases](https://github.com/SagerNet/sing-box/releases) (`windows-amd64`) — в `core\`
рядом с `run.pyw`. Другой путь задаётся в «Настройках».

Тесты — `python -m pytest tests`.

</details>

<details>
<summary><b>Сборка</b></summary>

```
pip install -r requirements-build.txt
deploy\run_build.bat              # exe → deploy\dist\XrayHub\
deploy\run_build_msi.bat          # MSI всех языков → deploy\dist\XrayHub-<версия>-<культура>.msi
```

Окружение WiX, установщик и выпуск — [docs/windows.md](docs/windows.md).

</details>

<details>
<summary><b>Документация</b></summary>

|                                              |                                                       |
|----------------------------------------------|-------------------------------------------------------|
| [docs/usage.md](docs/usage.md)               | руководство пользователя                              |
| [docs/architecture.md](docs/architecture.md) | пакеты и модули                                       |
| [docs/engine.md](docs/engine.md)             | xray, sing-box, схема маршрутизации                   |
| [docs/api.md](docs/api.md)                   | команды API xray, Clash API и файлы rule-set sing-box |
| [docs/state.md](docs/state.md)               | группы, правила, форматы `state.json` и архива        |
| [docs/gui.md](docs/gui.md)                   | интерфейс на Slint                                    |
| [docs/windows.md](docs/windows.md)           | WinAPI, лог, сборка, MSI, выпуск                      |
| [docs/testing.md](docs/testing.md)           | проверка в песочнице                                  |
| [CODESTYLE.md](CODESTYLE.md)                 | правила кода                                          |

</details>

## 📄 Лицензия

XrayHub — свободная программа под [GNU GPL v3 или более поздней версии](LICENSE) (GPL-3.0-or-later), Copyright (C) 2026
AleksandrLn. Её можно распространять и изменять на условиях GPL, без каких-либо гарантий; распространяющий сборку обязан
дать к ней исходный код.

- [Slint](https://slint.dev/) — по своей GPLv3 или Royalty-free лицензии; для второй виджет `AboutSlint` на странице «О
  программе» обязателен.
- Ядра xray (MPL-2.0) и sing-box (GPL-3.0-or-later) в сборке — отдельные программы без изменений: их лицензии и ссылки
  на исходники — в `bin\`, `bin\THIRD-PARTY.txt`.
- [psutil](https://github.com/giampaolo/psutil) — BSD-3-Clause, [urllib3](https://github.com/urllib3/urllib3) — MIT,
  загрузчик PyInstaller — GPL с исключением для собранных программ,
  флаги [flag-icons](https://github.com/lipis/flag-icons) — MIT.
