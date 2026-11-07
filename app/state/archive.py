"""Архив настроек (zip): settings.json, subscriptions.json, groups.json — части выбираются при сохранении и загрузке.

Ссылки между файлами — id из state.json: групп в правилах, подписок в ссылках групп. К подпискам ссылок групп
groups.json хранит их URL (sources): при загрузке ссылка переходит на подписку этого состояния с тем же URL, поэтому
группы загружаются и без subscriptions.json, и после добавления подписок под другими id. Сервер ссылки ищется по
id, затем по ключу и имени (Catalog.relink): сразу или после загрузки подписки. Сервера нет — группа всё равно
загружается, ссылка остаётся «нет в подписке» (missing). Незнакомые поля записей отбрасываются,
отсутствующие получают значения по умолчанию, записи без обязательных полей пропускаются (skipped)."""
from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from common.parser.models import Server
from common.texts import T
from .catalog import MANUAL
from .groups import GroupList
from .models import Group, Rule, Settings, Subscription, new_id
from .rules import RuleList
from .store import Store

SETTINGS, SUBS, GROUPS = "settings", "subscriptions", "groups"
PARTS = (SETTINGS, SUBS, GROUPS)

_ARCHIVE_VERSION = 1
_LOCAL = ("routing_enabled",)  # Settings: состояние этого компьютера, в архив не идёт
_SERVER_FIELDS = {f.name for f in fields(Server)}


@dataclass
class Archive:
    """Прочитанный архив; None — части нет. servers — по id подписки архива и MANUAL."""
    settings: Settings | None = None
    subs: list[Subscription] | None = None
    servers: dict[str, list[Server]] = field(default_factory=dict)
    groups: list[Group] | None = None
    rules: list[Rule] = field(default_factory=list)
    others: Rule | None = None
    selected: str = ""
    sources: dict[str, str] = field(default_factory=dict)  # id подписки архива → URL
    skipped: int = 0  # записи без обязательных полей

    @property
    def parts(self) -> set[str]:
        return {p for p, v in zip(PARTS, (self.settings, self.subs, self.groups)) if v is not None}

    @property
    def has_servers(self) -> bool:
        """Есть серверы подписок (не только добавленные вручную)."""
        return any(k != MANUAL and v for k, v in self.servers.items())


def dump(store: Store, parts: set[str], servers: bool) -> dict[str, bytes]:
    """Файлы архива: имя → JSON. Серверы, добавленные вручную, идут с подписками всегда, серверы подписок —
    при servers. Вызывать в потоке интерфейса: коллекции читаются без копий."""
    cat, out = store.catalog, {}
    if SETTINGS in parts:
        out[SETTINGS] = {"settings": {k: v for k, v in asdict(store.settings).items() if k not in _LOCAL}}
    if SUBS in parts:
        keep = cat.servers if servers else {MANUAL: cat.servers.get(MANUAL, [])}
        out[SUBS] = {"subscriptions": [asdict(s) for s in cat.subscriptions],
                     "servers": {k: [s.to_dict() for s in v] for k, v in keep.items()}}
    if GROUPS in parts:
        urls = {s.id: s.url for s in cat.subscriptions}
        out[GROUPS] = {"groups": [asdict(g) for g in store.groups], "rules": [asdict(r) for r in store.rules],
                       "others": asdict(store.rules.others), "selected": store.selected,
                       "sources": {r.sub_id: urls[r.sub_id] for g in store.groups for r in g.refs
                                   if r.sub_id in urls}}
    return {f"{k}.json": json.dumps({"version": _ARCHIVE_VERSION} | v, ensure_ascii=False, indent=1).encode()
            for k, v in out.items()}


def write(path: Path, files: dict[str, bytes]) -> None:
    """Через временный файл: прерванная запись не портит прежний архив. LZMA сжимает на четверть лучше deflate;
    Проводник Windows такой zip не открывает, 7-Zip — да. read читает и deflate."""
    tmp = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_LZMA) as z:
        for name, data in files.items():
            z.writestr(name, data)
    tmp.replace(path)


def _archived_server(d: dict) -> Server:
    return Server.from_dict({k: v for k, v in d.items() if k in _SERVER_FIELDS})


class _Taker:
    """Записи архива из словарей; запись, которую не разобрать, пропускается и считается в Archive.skipped."""

    def __init__(self, out: Archive) -> None:
        self.out = out

    def one[R](self, make: Callable[[dict], R], d: object) -> R | None:
        if d is None:
            return None
        try:
            return make(d)  # type: ignore[arg-type]
        except (TypeError, ValueError, AttributeError, KeyError):
            self.out.skipped += 1
            return None

    def all[R](self, make: Callable[[dict], R], items: object) -> list[R]:
        got = (self.one(make, d) for d in items) if isinstance(items, list) else ()
        return [x for x in got if x is not None]


def read(path: Path) -> Archive:
    """ValueError — не архив настроек или файл в нём не JSON; OSError — файл не прочитать."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            raw = {p: json.loads(z.read(f"{p}.json")) for p in PARTS if f"{p}.json" in names}
    except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(T.backup.not_archive.format(error=e)) from e
    if not raw or not all(isinstance(v, dict) for v in raw.values()):
        raise ValueError(T.backup.no_files)
    out = Archive()
    take = _Taker(out)
    if SETTINGS in raw:
        out.settings = take.one(Settings.from_dict, raw[SETTINGS].get("settings")) or Settings()
    if SUBS in raw:
        out.subs = take.all(Subscription.from_dict, raw[SUBS].get("subscriptions"))
        servers = raw[SUBS].get("servers")
        if isinstance(servers, dict):
            out.servers = {k: take.all(_archived_server, v) for k, v in servers.items()}
    if GROUPS in raw:
        d = raw[GROUPS]
        out.groups = take.all(Group.from_dict, d.get("groups"))
        out.rules = take.all(Rule.from_dict, d.get("rules"))
        out.others = take.one(Rule.from_dict, d.get("others"))
        out.selected = d.get("selected") if isinstance(d.get("selected"), str) else ""
        sources = d.get("sources")
        out.sources = {k: v for k, v in sources.items() if isinstance(v, str)} if isinstance(sources, dict) else {}
    return out


def settings(store: Store, found: Archive) -> Settings:
    """Настройки из архива; поля этого компьютера (_LOCAL) — текущие."""
    return replace(found.settings or Settings(), **{k: getattr(store.settings, k) for k in _LOCAL})


def put_subscriptions(store: Store, found: Archive, servers: bool, replace_all: bool) -> list[str]:
    """Подписки архива. Подписка с тем же URL уже есть — остаётся со своим id (ссылки групп не рвутся): при
    replace_all её поля и порядок — из архива, иначе она не меняется. Новые добавляются в конец; при replace_all
    подписки, которых нет в архиве, удаляются (Store.remove_subscription). servers — серверы подписок из архива,
    иначе у совпавших прежние. Серверы, добавленные вручную, при replace_all — из архива, иначе к своим
    добавляются новые. Возвращает id подписок без серверов: их нужно загрузить."""
    cat = store.catalog
    free, out, load = list(cat.subscriptions), [], []
    for sub in found.subs or []:
        lst = found.servers.get(sub.id) if servers else None
        if old := next((s for s in free if s.url == sub.url), None):
            free.remove(old)
            if not replace_all:
                continue
            sub.id = old.id
            if lst is None:
                lst, sub.updated = cat.servers.get(old.id, []), old.updated
        else:
            if any(s.id == sub.id for s in cat.subscriptions + out):
                sub.id = new_id()
            if lst is None:
                lst, sub.updated = [], 0
        out.append(sub)
        cat.set_servers(sub.id, lst)
        if not lst:
            load.append(sub.id)
    if replace_all:
        for old in free:
            store.remove_subscription(old.id)
    cat.subscriptions = out if replace_all else cat.subscriptions + out
    manual = found.servers.get(MANUAL, [])
    if not replace_all:
        have = {s.raw for s in cat.servers.get(MANUAL, [])}
        manual = cat.servers.get(MANUAL, []) + [s for s in manual if s.raw not in have]
    cat.set_servers(MANUAL, manual)
    return load


def _add_groups(store: Store, groups: GroupList, found: Archive, new_port: Callable[[], int]) -> list[Group]:
    """Группы и правила архива — к текущим (put_groups); возвращает добавленные группы."""
    moved, added = {}, []  # id группы архива → id в этом состоянии
    for g in groups:
        srv = store.catalog.find(g.pinned[0]) if g.auto and g.pinned else None
        if srv and (twin := store.auto_group(srv)):
            moved[g.id] = twin.id
            continue
        old = g.id
        if store.groups.get(g.id):
            g.id = new_id()
        moved[old] = g.id
        if not g.auto:
            g.name = store.groups.unique_name(g.name)
        if g.port and any(x.port == g.port for x in store.groups):
            g.port = new_port()
        store.groups.append(g)
        added.append(g)
    taken = {r.id for r in store.rules}
    for r in found.rules:
        if r.id in taken:
            r.id = new_id()
        r.group_id = moved.get(r.group_id, r.group_id)
        store.rules.append(r)
    if not store.selected_group():
        store.selected = moved.get(found.selected, "")
    return added


def put_groups(store: Store, found: Archive, replace_all: bool, new_port: Callable[[], int]) -> int:
    """Группы и правила архива; ссылка групп переходит на подписку с URL из sources (её нет — id прежний).
    replace_all — вместо текущих групп, правил, «Все остальные» и выбранной. Иначе добавляются: занятые id, имя
    обычной группы и порт (new_port) заменяются, автогруппа сервера, у которого она уже есть, не добавляется — её
    правила переходят в существующую; правила — после текущих; выбранная — из архива, только если её нет.
    Возвращает число ссылок добавленных групп без сервера: подписки нет или в загруженной подписке нет сервера
    (подписки, которые ещё загружаются, не считаются)."""
    cat = store.catalog
    by_url: dict[str, str] = {}
    for s in cat.subscriptions:
        by_url.setdefault(s.url, s.id)
    ids = {s.id for s in cat.subscriptions}
    move = {old: old if old in ids and cat.subscription(old).url == url else by_url.get(url, old)
            for old, url in found.sources.items()}
    groups = GroupList(found.groups or [])
    for g in groups:
        for r in g.refs:
            r.sub_id = move.get(r.sub_id, r.sub_id)
        cat.relink(g)
    if replace_all:
        store.groups = groups
        store.rules = RuleList(found.rules, found.others)
        store.selected = found.selected
    else:
        groups = _add_groups(store, groups, found, new_port)
    return sum(1 for g in groups for r in g.refs if r.sub_id != MANUAL and r.sub_id not in ids
               or (r.sub_id == MANUAL or cat.servers.get(r.sub_id)) and not cat.find(r))
