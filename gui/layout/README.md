# Макет интерфейса

Окна, страницы, диалоги и меню описаны деревом секций на уровне модуля, как `Dialog(Window(…))` в aiogram_dialog. Элементы — `gui/kit/elements.py`: секция только хранит аргументы, виджеты по ней строит рендерер `gui/kit/render.py` + `update.py` (пока — только проверочный экран `demo.py`). GUI строит код `gui/window.py`, `gui/pages/`, `gui/dialogs.py`. Колбэки и getter — методы класса владельца (`View(owner=GroupsPanel)`, `callback=GroupsPanel.on_add`), владельцы — `gui/owners/`. Цель и план — [PLAN.md](PLAN.md), устройство рендерера — [RENDERER.md](RENDERER.md).

| Модуль | Секции | Владелец |
|---|---|---|
| `window.py` | `main`, `tray` | `MainWindow` (`gui/owners/window.py`, так же и ниже) |
| `subscriptions.py` | `view`, `server_menu`, `section_menu`, `manual_menu` | `SubscriptionsView` |
| `groups.py` | `panel`, `group_menu` | `GroupsPanel` |
| `settings.py`, `log.py` | `page` | `SettingsPage`, `LogPage` |
| `dialogs.py` | `subscription`, `links`, `port`, `group` | `SubscriptionDialog`, `LinksDialog`, `PortDialog`, `GroupDialog` |
| `events.py` | события `App`, `Group` | подписчик класса: `MainWindow`, `GroupsPanel` |
| `states.py` | состояния `Nav`, `SubForm`, `LinksForm`, `PortForm`, `GroupForm` | — |
| `styles.py` | стили по имени, цвет тона `tone` | — |
| `parts.py` | составные секции `Status`, `Ping`, `NavTab` | — |
| `demo.py` | `page` — проверочный экран рендерера | `DemoOwner` (там же) |

## Запись

```python
Секция(
    значение,                                # текст литералом, D.x, U.x, Fmt, If
    параметр=…,                              # параметры элемента: Entry(placeholder=…, delay=250), Each(key="id")
    owner=GroupsPanel,                       # View: класс владельца, getter и колбэки — его методы
    getter=GroupsPanel.get_groups,           # данные для D.* в поддереве
    ui=SubsUi,                               # состояние экрана для U.*: dataclass или Owner.new_draft
    state=Nav.log,                           # показана, пока активно: State — ребёнок Switch; группа — Switch, Dialog
    when=D.sub_id == MANUAL,                 # секция есть, пока условие истинно
    disabled=~D.server_id,                   # недоступна, пока условие истинно
    callback=GroupsPanel.on_port_toggle,     # действие или {"click": …, "dblclick": …, "menu": …}
    subscribe=[Group, PortForm],             # классы событий и группы состояний, на которые подписан владелец
    style=s.member,                          # стиль из styles.py
)[
    вложенные секции,
]
```

Все поля необязательны. Параметры — `_options` класса элемента, неизвестный — `TypeError` при импорте макета. `[…]` возвращает копию секции с детьми, поэтому одна секция (`_member`, `_chip`) может стоять в разных местах.

В модулях экранов — только структура, тексты и привязки; `Pad`, `Font` и словари стилей — в `styles.py` (`from . import styles as s`). Стили складываются через `|` (`s.small | FILL`, `s.accent | s.end`), вариант по данным — целым стилем: `style=If(D.active, s.row_active, s.row)`. Повторяющиеся секции — переменные модуля с `_` (`_member`, `_server_row`). Меню объявляются до секций, которые на них ссылаются. Повторяющийся кусок — подкласс элемента в `parts.py`: заполняет аргументы или детей базового (`Ping(D.ping)` — `Text` с текстом и цветом задержки, `NavTab("☰", "Подписки")` — `Tab` со значком и подписью), рендерер видит базовый.

| Значение | Смысл |
|---|---|
| `"+ Подписка"` | текст интерфейса |
| `Fmt("{shown} из {total}")` | шаблон, подстановка — данными секции |
| `Fmt("XrayHub — {status}", status=D.core_title)` | шаблон с указанными значениями |
| `D.status`, `~D.enabled` | данные getter, `~` — отрицание |
| `U.query` | состояние экрана (`ui`) |
| `D.sub_id == MANUAL`, `D.url.startswith("https")`, `(D.shown == 0) & D.query` | условие над данными (`magic_filter`) |
| `If(D.enabled, "Выключить", "Включить")` | значение по условию: текст, style, параметр, callback; без третьего — пустое |
| `tone(D.tone)` | цвет тона `"ok"`, `"wait"`, `"error"`, `"off"` |
| `D.ping.func(ping_text)[0]` | функция над данными (`magic_filter`) |
| `Nav.log` | состояние из `states.py` |
| `GroupsPanel.get_groups` | getter — метод владельца |
| `GroupsPanel.on_unbind`, `Call(GroupsPanel.on_move, D.id)` | колбэк — метод владельца; с аргументами — `Call` |
| `Group.remove`, `App.copy(D.socks)` | событие из `events.py` |
| `callback=PortForm.change` | переключить на состояние, открыть его диалог |
| `binding_menu` | меню — сама секция `Menu` |

Статичные тексты интерфейса пишутся в макете литералом; `gui/kit/texts.toml` — для текстов, которые формирует код (тосты, подтверждения, ошибки). Шаблоны форматируются данными, данные как шаблон не форматируются: `{…}` в имени сервера безопасны.

## Данные

- `getter` — метод владельца, возвращает объект с атрибутами (dataclass, `SimpleNamespace`): `D` — `magic_filter`, по dict он не разрешается; есть у корня `View`/`Window`/`Tray`/`Dialog`, где нужны данные. Меню getter не имеет: его данные — элемент, на котором оно открыто. Подменю — `Item` с детьми: `Item("Перенести в группу")[Each(D.others, key="id")[Item(D.name, callback=…)]]`.
- Getter чистый: читает store, контроллер и `self.ui`, ничего не меняет. Отдаёт факты, а не вид: `active`, `selected`, `collapsed`, `tone`, `ping`; цвет и текст по ним выбирает макет (`If`, `tone`, `parts.py`). Hover рисует рендерер по style `hover`, в данных его нет.
- `ui` — состояние экрана, которого нет в store: строка поиска, черновик формы. `ui=Класс` — dataclass, создаётся без аргументов; `ui=Owner.new_draft` — метод владельца строит его. У `View`/`Window` экземпляр живёт с окном, у `Dialog` — одно открытие, `new_draft` получает элемент, с которого диалог открыт. Владелец видит его как `self.ui`, `U.имя` — поле ui ближайшего корня.
- `Each` сверяет элементы по полю `key`: новые создаёт, пропавшие удаляет.
- `D.имя` ищется в текущем элементе `Each`, затем во внешних, затем в корне. `D` в стиле из `styles.py` — данные секции, к которой стиль применён.
- `when` — секция есть, пока условие истинно; `disabled` — недоступна. Условие — `D`-выражение или `State` (истинно, пока активно). Пустой цвет (`If` без третьего, ключа нет в стиле): `bg` — фон родителя с учётом его `hover`, `color` — `TEXT`, `hover` — без подсветки.

## Владелец

- Класс в `gui/owners/`, модуль на экран; виджеты не строит. Макет импортирует владельца, владелец макет — нет: классы `ui` (`SubsUi`, `WindowUi`, черновики) лежат у владельца, общие с макетом — только `states.py` и `events.py`.
- Страницы получают `MainWindow`: у него `ctrl`, `toast(text, tone)`, `check_xray()`, `core_status()`, `busy` (обновляемые подписки).
- До первого getter рендерер присваивает владельцу `ui` и `manager`. `manager`: `switch_to(state)`, `current(group)`; `done(result)` — у диалога: закрыть и отдать результат подписчику группы; `widget(id)` — виджет `TextBox(id=…)`; `root` — корневой Tk-виджет для того, что вне макета (буфер обмена, `messagebox`, `filedialog`, `withdraw`/`deiconify`); `tray` — значок трея или `None`.
- Диалог: `new_draft(item)` — черновик, `on_ok()` — текст ошибки или `self.manager.done(результат)`.
- `MainWindow`: `Window(start=MainWindow.on_start, poll=MainWindow.on_poll)`. `on_poll` разбирает `ctrl.events`: данные (группы, порты, пинги, ядро) уже в контроллере, их показывает перерисовка; в `_events` — тост, лог, `busy`, статистика и трей.

## Колбэки и события

- `callback` — основное действие: нажатие у `Button`/`Item`/`Row`/`Text`/`Tab`/`Tray`, новое значение у `Toggle`/`Entry`/`Combo`, submit у `Dialog`, закрытие у `Window`. Несколько действий — словарь: `click`, `dblclick`, `menu` (меню по правой кнопке).
- Значение `callback`: `Owner.on_x` — метод владельца (класс из `View(owner=…)`), используется по умолчанию; событие из `events.py` — для действия, которое вызывается вне модуля владельца (`group_menu` открывается и с рамки группы, и с чипа в «Подписках»; копирование с тостом — у `MainWindow`); `State` — переключить на него, у группы диалога — открыть диалог с текущим элементом `Each` как данными; `Menu` — открыть меню.
- `subscribe` корня владельца — список классов событий и групп состояний. Обработчик — метод по имени `on_класс_атрибут` (`State._method`, `Event._method`): `Group.remove` → `on_group_remove`, `SubForm.new` → `on_sub_form_new`; нет метода — ошибка при построении. Для группы метод получает результат диалога в этом состоянии и элемент, с которого диалог открыт; возвращённый текст — ошибка в диалоге, пустой — диалог закрывается. Тот же метод может быть колбэком: `GroupsPanel.on_group_toggle` вместо `Group.toggle`.
- Аргументы одинаковые: без скобок — текущий элемент `Each` (вне `Each` — без аргументов), `Call(Owner.on_x, D.a, D.b)` / `App.copy(D.a)` — перечисленные значения. Значение `Toggle`, `Entry`, `Combo` — последним аргументом.

## Параметры

| Параметр | Элементы |
|---|---|
| `owner` | `View`, `Window`, `Dialog`, `Tray`: класс владельца |
| `size`, `minsize` | `Window`: `(ширина, высота)` |
| `start`, `poll` | `Window`: метод владельца после показа окна; каждые 100 мс, вернул `True` — перерисовка |
| `width`, `enter` | `Dialog`: ширина; `"none"` — Enter без submit |
| `icon`, `hint` | `Button`: значок `gui/kit/icons.py`, подсказка (у кнопки без текста обязательна) |
| `diameter`, `big`, `hint` | `Power`: пиксели; `big` — подпись и таймер внутри, значение — `(подпись, таймер)` |
| `icon`, `tooltip` | `Tray` |
| `key` | `Each` |
| `hint` | `Field`: подсказка под виджетом |
| `placeholder`, `delay`, `focus`, `select` | `Entry`; `delay` — запись в `U`/callback после паузы ввода, мс |
| `options` | `Combo` |
| `focus`, `readonly`, `id` | `TextBox`; `id` — доступ владельца к виджету (строки лога) |
| `timeout` | `Toast`, мс |

## Обновление

- Всё, что меняется на экране, — данные getter, `ui` и активный `State`: текст, видимость (`when`), стили, `disabled`, показанная страница. Литералы — постоянные.
- Владелец виджеты не трогает (кроме `id`) и перерисовку не вызывает: меняет `self.ui` или вызывает `ctrl.*`. После каждого колбэка и после такта `MainWindow.on_poll`, в котором были события контроллера, рендерер вызывает getter-ы показанных секций и применяет только разницу; сотня пингов за такт — одна перерисовка. Какой секции касается событие, не указывается: в `MainWindow._events` остаётся то, что не данные, — тост и строки лога.
- Скрыть и показать — `when` на любой секции (`Tab`, `Button`, строка, целая `Col`), недоступность — `disabled`. Секция, у которой по условию меняется только значение или стиль, — одна, с `If`, а не пара с противоположными `when`.
- Состояния, как в aiogram_dialog: группа `StatesGroup` в `states.py`, в ней активно одно `State` или ни одного. Активное хранит окно — одно на его дерево, включённые `View` и диалоги. Переключает `callback=State` (`Button`, `Item`, `Tab`) или владелец — `self.manager.switch_to(Nav.settings)` (при старте без xray), читает — `self.manager.current(Nav)`.
- Переключаемые страницы — `Switch(state=Nav)`: группа — источник, у каждого ребёнка `state` из неё. Показан ребёнок с активным состоянием группы, остальные скрыты; пока ничего не активно, активен первый. `Tab(callback=Nav.log)` переключает тот же источник и выделена, пока её состояние активно.
- `Dialog(state=SubForm)` открыт, пока активно состояние группы; закрытие снимает его. Внутри — `If(SubForm.new, …, …)` для отличий «добавить»/«изменить».
- Поле ввода `Entry`, `Toggle`, `Combo`, `TextBox`: с `U.x` пишет ввод в `ui.x` (`Entry(U.query)` — поиск, поля диалога и настроек), callback не нужен; с `D.x` показывает данные, изменение уходит в callback, данные меняет владелец (`Toggle(D.routing, callback=GroupsPanel.on_routing)`).
- `Toast(U.toast)`: владелец пишет текст в ui, по `timeout` тост пишет пустое.
- Флаги для одного условия getter не отдаёт: `when=D.sub_id == MANUAL`, а не `D.manual`.

## Раскладка

Flex-модель Bootstrap: контейнер ставит детей в порядке записи — `Row` слева направо, `Col`, `Card`, `Scroll`, `View`, `Window`, `Dialog` сверху вниз. `Each` прозрачен: его копии встают в родителя. Экран «Подписки»:

```
Window ── Row ─┬─ Col навигации   size 64
               └─ Switch Nav      size "fill"
                   └─ Row ─┬─ subscriptions.view   size "fill"
                           └─ groups.panel         size 420
groups.panel ── Header · Power · Button · Scroll (size "fill") [Each → _group_box …] · Row (маршрутизация) · Row (ядро)
```

- `size` — размер по оси родителя: нет — по содержимому (`col-auto`), число — пиксели, `"fill"` — остаток, поровну между всеми `"fill"` (`col`, `flex-grow-1`). Элемент справа в строке — после соседа с `"fill"`: `[Dot, Text(size "fill"), Toggle]`.
- Поперёк оси дети растягиваются (`stretch`). `align` контейнера — для всех детей, `self` элемента — для него: `"start"`, `"center"`, `"end"`, `"stretch"`.
- `justify` — детей вдоль оси при свободном месте: `"start"`, `"center"`, `"end"`, `"between"`.
- `gap` — пиксели между детьми, `p` — `Pad` внутри: у контейнера до детей, у текста вокруг текста. Отступы задаёт родитель через `p` и `gap`; `m` — `Pad` снаружи элемента, для исключений.

## style

| Ключ | Смысл |
|---|---|
| `size`, `align`, `self`, `justify`, `gap`, `m`, `p` | раскладка, см. выше |
| `font` | `Font(size, bold=False)` |
| `color`, `bg`, `hover`, `outline`, `selected` | цвета `gui/kit/theme.py` |
| `kind` | `Button`: `"accent"`, `"tool"` |
| `active` | `Power`: свечение и яркая обводка |
| `chars`, `lines`, `wrap` | ширина в символах, высота в строках, перенос в пикселях (`"none"` у `TextBox`) |
| `text` | выравнивание текста: `"start"`, `"center"`, `"end"` |
| `cursor` | `"hand"` |
| `inline`, `narrow` | `Form` — подпись слева, `Field` — виджет не растягивается |

Числа — пиксели при 96 dpi (`theme.px`). У `Header`, `Title`, `Actions` вид по умолчанию задаёт рендерер.

## Вне макета

`messagebox`, `filedialog`, буфер обмена, общее меню полей ввода (`widgets.edit_bindings`), иконка окна, `report_callback_exception`.
