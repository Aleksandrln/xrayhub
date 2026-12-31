"""app/state/upgrade.py: данные прежних версий XrayHub — из state.json и из архива настроек."""
import json

from app.state import archive
from app.state.catalog import MANUAL
from app.state.store import Store
from fakes import loaded, servers

_FLAT = {"address": "h.com", "port": 443, "id": "u", "encryption": "none"}
_NESTED = {"vnext": [{"address": "h.com", "port": 443, "users": [{"id": "u", "encryption": "none"}]}]}


def test_nested_servers(tmp_path):
    """До 0.5: серверы с settings.vnext (0.2 и раньше), ссылка и xray-JSON, читаются в нынешнем виде; остальное, в том
    числе id, прежнее."""
    want = servers("vless://u@h.com:443") + servers(json.dumps(
        {"outbounds": [{"protocol": "vless", "settings": _FLAT}, {"protocol": "freedom"}]}))
    store = Store(tmp_path)
    store.catalog.set_servers(MANUAL, want)
    store.save()

    def old(text: bytes) -> bytes:
        """Файл в виде 0.2."""
        d = json.loads(text)
        link, config = d["servers"][MANUAL]
        link["outbound"]["settings"] = config["config"]["outbounds"][0]["settings"] = _NESTED
        return json.dumps(d).encode()
    files = archive.dump(store, {archive.SUBS}, servers=True)
    archive.write(tmp_path / "a.zip", {name: old(data) for name, data in files.items()})
    store.path.write_bytes(old(store.path.read_bytes()))
    assert loaded(tmp_path).catalog.servers_in(MANUAL) == want
    assert archive.read(tmp_path / "a.zip").servers == {MANUAL: want}
