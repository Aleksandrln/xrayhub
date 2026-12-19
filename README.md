<p align="center">
  <img src="docs/images/logo.png" width="96" alt="XrayHub">
</p>

<h1 align="center">XrayHub</h1>

<p align="center">
  <img src="docs/images/routing-idea.png" width="820" alt="Приложения → правила XrayHub → группы → VPN-серверы">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white" alt="Windows 10 | 11">
  <img src="https://img.shields.io/badge/Python-3.15-3776AB?logo=python&logoColor=white" alt="Python 3.15">
  <img src="https://img.shields.io/badge/UI-Slint-2379F4" alt="Slint">
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-blue" alt="GPL-3.0-or-later">
</p>

XrayHub — клиент Xray для Windows, который позволяет одновременно использовать несколько VPN-подключений и позволяет
юзерут выбирать, через какое из подключений пройдет трафик какого приложения через какое подключение пойдет.

Можно настроить отдельные маршруты для браузера, мессенджера, игр и других программ. Одни приложения будут работать
через VPN, другие — напрямую, а ненужные соединения можно блокировать.

XrayHub - предоставляет как локальные SOCKS5/HTTP-прокси (не требует прав Администратора), так и системную маршрутизацию
через TUN.
Не нужно запускать несколько VPN-клиентов или постоянно переключать подключения вручную.

# 📦 Установка

XrayHub работает на Windows 10 и 11 (x64).

1. Скачайте последнюю версию установщика MSI из раздела [Releases](https://github.com/AleksandrLn/XrayHub/releases).
2. Запустите установщик и следуйте инструкциям.

Программа, по умолчанию, устанавливается в каталог текущего пользователя `%LocalAppData%\Programs\XrayHub\`, права
администратора не требуются.

**Дополнительная настройка не требуется:** ядра Xray и sing-box уже включены в установщик.

Для обновления скачайте новую версию и установите её поверх предыдущей — ваши настройки и подписки сохранятся.

# 🚀 Быстрый старт

После установки запустите XrayHub и выполните несколько простых шагов:

1. **Добавьте подписку**. Нажмите «+ Подписка» и укажите URL вашей подписки (как и в любом VPN-клиенте).
2. **Настройте маршрутизацию приложений**. Откройте страницу «Правила», добавьте нужные приложения и укажите, через
   какую группу\группы отправлять их трафик.
3. Не забудьте установить правила для «Все остальные».

Подробно — [руководство](docs/usage.md).

# 🧭 Как пользоваться

Ключевой элемент интерфейса «Группа».  
Новые группы можно создавать как на странице «Серверы» так и на странице «Правила».

1. Создаешь еще группу. Например: «SSH»
2. Вещаешь на неё нужные тебе приложения, можешь даже назначить локальный порт
3. Указываешь для неё VPN-сервер.

Все трафик приложений привязанных к этой группе идет через указанный VPN-сервер.
Остальные приложения подчиняются правилу «Все остальные» на странице «Правила».

Примечание: для системной маршрутизации через TUN Windows запросит разрешение администратора. Самому XrayHub права
администратора не нужны.

# Интерфейс

<p align="center">
  <img src="docs/images/main-window.png" width="900" alt="Главное окно: серверы подписок, группы, приложения групп">
</p>

# ✨ Возможности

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
