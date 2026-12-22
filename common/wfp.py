"""Блокировка сети фильтрами Windows Filtering Platform (fwpuclnt.dll) на время обновления. Нужны права
администратора. Сеанс — динамический: фильтры исчезают вместе с процессом, который их поставил, даже при его падении.
На других ОС — заглушки."""
from __future__ import annotations

import ctypes
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from . import winapi

_OUT4 = "c38d57d1-05a7-4c33-904f-7fbceee60e82"   # FWPM_LAYER_ALE_AUTH_CONNECT_V4
_OUT6 = "4a72393b-319f-44bc-84c3-ba54dcb3b6b4"   # FWPM_LAYER_ALE_AUTH_CONNECT_V6
_IN4 = "e1cd9fe7-f4b5-4273-96c0-592e487b8650"    # FWPM_LAYER_ALE_AUTH_RECV_ACCEPT_V4
_IN6 = "a3b42c97-9f04-4672-b87e-cee9c483257f"    # FWPM_LAYER_ALE_AUTH_RECV_ACCEPT_V6
_V4, _V6 = (_OUT4, _IN4), (_OUT6, _IN6)

_APP_ID = "d78e1e87-8644-4ea5-9437-d809ecefc971"        # FWPM_CONDITION_*
_FLAGS = "632ce23b-5167-435c-86d7-e903684aa80c"
_PROTOCOL = "3971ef2b-623e-4f9a-8cb1-6e79b806b9a7"
_LOCAL_PORT = "0c1ba1af-5765-453f-af22-a8f791ac775b"
_REMOTE_PORT = "c35a604d-d22b-4e1a-91b4-68f674ee674b"
_REMOTE_ADDRESS = "b235ae9a-1d64-49b8-a44c-5ff3d9095045"

_UINT8, _UINT16, _UINT32, _BLOB, _V6_MASK = 1, 2, 3, 12, 0x101   # FWP_DATA_TYPE
_EQUAL, _FLAGS_ALL_SET = 0, 6                                   # FWP_MATCH_TYPE
_BLOCK, _PERMIT = 0x1001, 0x1002                                # FWP_ACTION_TYPE
_LOOPBACK = 1                                                   # FWP_CONDITION_FLAG_IS_LOOPBACK
_DYNAMIC = 1                                                    # FWPM_SESSION_FLAG_DYNAMIC
_AUTHN_DEFAULT = 0xFFFFFFFF                                     # RPC_C_AUTHN_DEFAULT
_UDP, _ICMPV6 = 17, 58
_LINK_LOCAL, _MULTICAST = (0xFE80, 10), (0xFF00, 8)             # fe80::/10, ff00::/8: первые 16 бит, длина
_DISPLAY_NAME = "XrayHub update"                                # сеанс, подслой и фильтры в списках WFP


class _Guid(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_uint8 * 8)]


class _Display(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p), ("description", ctypes.c_wchar_p)]


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


class _Value(ctypes.Structure):
    """FWP_VALUE0, FWP_CONDITION_VALUE0: число до 32 бит или указатель."""
    _fields_ = [("type", ctypes.c_uint32), ("value", ctypes.c_uint64)]


class _V6Mask(ctypes.Structure):
    _fields_ = [("addr", ctypes.c_uint8 * 16), ("prefix", ctypes.c_uint8)]


class _Condition(ctypes.Structure):
    _fields_ = [("field", _Guid), ("match", ctypes.c_uint32), ("value", _Value)]


class _Session(ctypes.Structure):
    _fields_ = [("key", _Guid), ("display", _Display), ("flags", ctypes.c_uint32), ("wait", ctypes.c_uint32),
                ("pid", ctypes.c_uint32), ("sid", ctypes.c_void_p), ("user", ctypes.c_wchar_p),
                ("kernel", ctypes.c_int32)]


class _SubLayer(ctypes.Structure):
    _fields_ = [("key", _Guid), ("display", _Display), ("flags", ctypes.c_uint32), ("provider", ctypes.c_void_p),
                ("data", _Blob), ("weight", ctypes.c_uint16)]


class _Filter(ctypes.Structure):
    _fields_ = [("key", _Guid), ("display", _Display), ("flags", ctypes.c_uint32), ("provider", ctypes.c_void_p),
                ("data", _Blob), ("layer", _Guid), ("sublayer", _Guid), ("weight", _Value),
                ("count", ctypes.c_uint32), ("conditions", ctypes.POINTER(_Condition)), ("action", ctypes.c_uint32),
                ("callout", _Guid), ("context", ctypes.c_uint64 * 2), ("reserved", ctypes.c_void_p),
                ("id", ctypes.c_uint64), ("effective", _Value)]


@dataclass(frozen=True)
class _Rule:
    """Фильтр для каждого из layers. conditions: (поле, тип значения, значение), действуют все сразу."""
    action: int
    layers: tuple[str, ...]
    conditions: tuple[tuple[str, int, object], ...] = ()


if winapi.IS_WINDOWS:
    _fwp = ctypes.WinDLL("fwpuclnt")
    _HANDLE, _PTR = ctypes.c_void_p, ctypes.c_void_p
    for _func, _args in {
        "FwpmEngineOpen0": (ctypes.c_wchar_p, ctypes.c_uint32, _PTR, ctypes.POINTER(_Session),
                            ctypes.POINTER(_HANDLE)),
        "FwpmEngineClose0": (_HANDLE,),
        "FwpmTransactionBegin0": (_HANDLE, ctypes.c_uint32),
        "FwpmTransactionCommit0": (_HANDLE,),
        "FwpmSubLayerAdd0": (_HANDLE, ctypes.POINTER(_SubLayer), _PTR),
        "FwpmFilterAdd0": (_HANDLE, ctypes.POINTER(_Filter), _PTR, _PTR),
        "FwpmGetAppIdFromFileName0": (ctypes.c_wchar_p, ctypes.POINTER(ctypes.POINTER(_Blob))),
    }.items():
        getattr(_fwp, _func).argtypes = _args
        getattr(_fwp, _func).restype = ctypes.c_uint32


def _guid(text: str) -> _Guid:
    return _Guid.from_buffer_copy(uuid.UUID(text).bytes_le)


def _wfp_rules(cores: list[object], app: object, rdp: int) -> Iterator[_Rule]:
    """cores, app — идентификаторы программ (_app_id). Обмен DHCP и соседей IPv6 — чтобы за время блокировки не
    пропали адрес и шлюз. app — XrayHub: UDP по IPv6, иначе проверка маршрута IPv6 (services/tun._ipv6_mode) в новой
    версии решит, что его нет, и IPv6 пойдёт мимо TUN. rdp — порт удалённого рабочего стола (0 — нет): и на исходящих
    слоях, потому что с новыми фильтрами Windows проверяет заново и уже открытые соединения."""
    yield _Rule(_BLOCK, _V4 + _V6)
    yield _Rule(_PERMIT, _V4 + _V6, ((_FLAGS, _UINT32, _LOOPBACK),))
    for core in cores:
        yield _Rule(_PERMIT, _V4 + _V6, ((_APP_ID, _BLOB, core),))
    yield _Rule(_PERMIT, (_OUT6,), ((_APP_ID, _BLOB, app), (_PROTOCOL, _UINT8, _UDP)))
    if rdp:
        yield _Rule(_PERMIT, _V4 + _V6, ((_LOCAL_PORT, _UINT16, rdp),))
    for layers, client, server in ((_V4, 68, 67), (_V6, 546, 547)):
        yield _Rule(_PERMIT, layers, ((_PROTOCOL, _UINT8, _UDP), (_LOCAL_PORT, _UINT16, client),
                                      (_REMOTE_PORT, _UINT16, server)))
    for net in (_LINK_LOCAL, _MULTICAST):
        yield _Rule(_PERMIT, _V6, ((_PROTOCOL, _UINT8, _ICMPV6), (_REMOTE_ADDRESS, _V6_MASK, net)))


def _value(kind: int, value: object, keep: list) -> _Value:
    """keep держит структуру, на которую указывает значение, до вызова FwpmFilterAdd0."""
    if kind == _V6_MASK:
        head, prefix = value
        mask = _V6Mask((ctypes.c_uint8 * 16)(head >> 8, head & 0xFF), prefix)
        keep.append(mask)
        return _Value(kind, ctypes.addressof(mask))
    if kind == _BLOB:
        return _Value(kind, ctypes.addressof(value.contents))
    return _Value(kind, value)


def _wfp_filter(rule: _Rule, layer: str, sublayer: _Guid, keep: list) -> _Filter:
    """Разрешение весит больше запрета: внутри своего подслоя решает фильтр с наибольшим весом."""
    conditions = (_Condition * len(rule.conditions))(*(
        _Condition(_guid(field), _FLAGS_ALL_SET if field == _FLAGS else _EQUAL, _value(kind, value, keep))
        for field, kind, value in rule.conditions))
    keep.append(conditions)
    return _Filter(display=_Display(_DISPLAY_NAME), layer=_guid(layer), sublayer=sublayer,
                   weight=_Value(_UINT8, 15 if rule.action == _PERMIT else 0), count=len(conditions),
                   conditions=ctypes.cast(conditions, ctypes.POINTER(_Condition)), action=rule.action)


def _fwpm(name: str, *args: object) -> None:
    if code := getattr(_fwp, name)(*args):
        raise OSError(f"{name}: 0x{code:08X} {ctypes.FormatError(ctypes.c_int32(code).value).strip()}")


def _app_id(path: str) -> object:
    """Программа для условия ALE_APP_ID: путь файла, поэтому замена файла установщиком его не меняет. Путь — настоящий:
    с коротким именем 8.3 или ссылкой фильтр процесс не узнает."""
    blob = ctypes.POINTER(_Blob)()
    _fwpm("FwpmGetAppIdFromFileName0", os.path.realpath(path), ctypes.byref(blob))
    return blob


def release(handle: int) -> None:
    """Снять блокировку."""
    if winapi.IS_WINDOWS and handle:
        _fwp.FwpmEngineClose0(handle)


def block(cores: list[str], app: str) -> int:
    """Запретить все соединения, входящие и исходящие, кроме localhost, программ cores (пути exe), DHCP, соседей
    IPv6, удалённого рабочего стола к этому компьютеру и UDP по IPv6 у app (_wfp_rules).
    Дескриптор для release. OSError — не вышло, сеть не тронута."""
    if not winapi.IS_WINDOWS:
        return 0
    rules = list(_wfp_rules([_app_id(p) for p in cores], _app_id(app), winapi.rdp_port()))
    handle = ctypes.c_void_p()
    _fwpm("FwpmEngineOpen0", None, _AUTHN_DEFAULT, None,
          ctypes.byref(_Session(display=_Display(_DISPLAY_NAME), flags=_DYNAMIC)), ctypes.byref(handle))
    try:
        _fwpm("FwpmTransactionBegin0", handle, 0)
        sublayer = _guid(str(uuid.uuid4()))
        _fwpm("FwpmSubLayerAdd0", handle, ctypes.byref(
            _SubLayer(key=sublayer, display=_Display(_DISPLAY_NAME), weight=0xFFFF)), None)
        for rule in rules:
            for layer in rule.layers:
                keep: list = []
                _fwpm("FwpmFilterAdd0", handle, ctypes.byref(_wfp_filter(rule, layer, sublayer, keep)), None, None)
        _fwpm("FwpmTransactionCommit0", handle)
    except OSError:
        release(handle.value)
        raise
    return handle.value
