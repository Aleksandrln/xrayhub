"""Разбор ссылок/подписок и сборка фрагментов. Запуск: python -m pytest tests"""
import base64
import json

from engine import xrayconf
from common.parser.parse import _parse_link, parse_text, subscription_url

VLESS_REALITY = ("vless://b831381d-6324-4d53-ad4f-8cda48b30811@1.2.3.4:443?type=xhttp&security=reality"
                 "&sni=example.com&fp=chrome&pbk=Z84J2IelR9ch3k8VtlVhhs5ycBUlXA7wHBWcBrjqnAw&sid=6ba8"
                 "&path=%2Fx&mode=auto#%F0%9F%87%A7%F0%9F%87%B7%20Brazil")


def test_vless_reality_xhttp():
    s = _parse_link(VLESS_REALITY)
    assert s.name == "🇧🇷 Brazil" and s.label == "VLESS / XHTTP / REALITY"
    ss = s.outbound["streamSettings"]
    assert ss["xhttpSettings"] == {"path": "/x", "mode": "auto"}
    assert ss["realitySettings"]["publicKey"].startswith("Z84J")
    assert s.outbound["settings"]["vnext"][0]["users"][0]["encryption"] == "none"


def test_vmess_trojan_ss():
    vm = {"v": "2", "ps": "vm", "add": "h.com", "port": "443", "id": "u", "net": "ws", "path": "/w",
          "host": "h.com", "tls": "tls", "sni": "h.com"}
    s = _parse_link("vmess://" + base64.b64encode(json.dumps(vm).encode()).decode())
    assert s.outbound["streamSettings"]["wsSettings"] == {"path": "/w", "host": "h.com"}
    t = _parse_link("trojan://pass@h.com:443?sni=h.com#tr")
    assert t.outbound["streamSettings"]["security"] == "tls"
    ss = _parse_link("ss://" + base64.urlsafe_b64encode(b"aes-128-gcm:p@ss").decode() + "@h.com:8388#ss")
    assert ss.outbound["settings"]["servers"][0] == {"address": "h.com", "port": 8388,
                                                      "method": "aes-128-gcm", "password": "p@ss"}


def test_subscription_base64_and_skips():
    body = base64.b64encode(f"{VLESS_REALITY}\nhapp://routing/xyz\nnot a link".encode()).decode()
    servers, errors = parse_text(body)
    assert len(servers) == 1 and len(errors) == 1


def test_json_config_fragment_remaps_tags():
    cfg = {"remarks": "Auto",
           "inbounds": [{"tag": "socks", "protocol": "socks", "port": 10808}],
           "outbounds": [{"tag": "proxy-a", **_parse_link(VLESS_REALITY).outbound},
                         {"tag": "proxy-b", **_parse_link(VLESS_REALITY).outbound},
                         {"tag": "direct", "protocol": "freedom"}],
           "routing": {"balancers": [{"tag": "auto", "selector": ["proxy-"], "strategy": {"type": "leastPing"}}],
                       "rules": [{"type": "field", "domain": ["geosite:private"], "outboundTag": "direct"},
                                 {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
                                 {"type": "field", "inboundTag": ["socks"], "balancerTag": "auto"}]}}
    s = parse_text(json.dumps([cfg]))[0][0]
    f = xrayconf.fragment(s, 10809, 7)
    assert f.outbound_tags == ["obs-10809-7-proxy-a", "obs-10809-7-proxy-b", "obs-10809-7-direct"]
    assert f.balancers[0]["selector"] == ["obs-10809-7-proxy-"]
    assert f.balancers[0]["fallbackTag"] == "obs-10809-7-proxy-a"
    assert [r.get("outboundTag") or r.get("balancerTag") for r in f.rules] == [
        "obs-10809-7-direct", "bl-10809-7-auto", "obs-10809-7-proxy-a"]  # правило для api отброшено
    assert all(r["inboundTag"] == ["in-10809"] for r in f.rules)


def test_full_config_default_is_block():
    c = xrayconf.full_config(xrayconf.base_config(1234), [xrayconf.fragment(_parse_link(VLESS_REALITY), 10808, 1)])
    assert c["outbounds"][0]["protocol"] == "blackhole"
    assert c["inbounds"][0]["protocol"] == "mixed"


def test_happ_server_description():
    desc = base64.b64encode("Для LTE".encode()).decode()
    s = _parse_link(f"vless://u@h.com:443?type=tcp#DE%20Berlin?serverDescription={desc}")
    assert s.name == "DE Berlin · Для LTE"


def test_subscription_url():
    assert subscription_url("happ://add/https://s.example.ru/aw_Bun") == "https://s.example.ru/aw_Bun"
    assert subscription_url("https://s.example.com/sub/8Waj/") == "https://s.example.com/sub/8Waj/"
    assert subscription_url("https://s.example.com:8443/sub/x") == "https://s.example.com:8443/sub/x"
    assert subscription_url("http://user:pass@1.2.3.4:8080#proxy") is None
    assert subscription_url("https://1.2.3.4:8443") is None
    assert subscription_url("happ://crypt4/abc") is None
    assert subscription_url(VLESS_REALITY) is None


def test_local_ports():
    """Порты на этом компьютере, к которым подключается xray: ссылка и все outbounds xray-JSON."""
    assert parse_text("socks://127.0.0.1:2080#a\n")[0][0].local_ports == {2080}
    assert parse_text("trojan://pass@h.com:443#a\n")[0][0].local_ports == set()
    cfg = {"outbounds": [
        {"protocol": "vless", "settings": {"vnext": [{"address": "x.com", "port": 443}]},
         "streamSettings": {"sockopt": {"dialerProxy": "chain"}}},
        {"tag": "chain", "protocol": "socks", "settings": {"servers": [{"address": "localhost", "port": 1080}]}},
        {"protocol": "wireguard", "settings": {"peers": [{"endpoint": "[::1]:51820"}]}},
        {"protocol": "freedom", "settings": {}}]}
    srv = parse_text(json.dumps(cfg))[0][0]
    assert srv.is_json and srv.local_ports == {1080, 51820}
