"""Разбор ссылок/подписок и сборка фрагментов. Запуск: python -m pytest tests"""
import base64
import json
from urllib.parse import quote

import pytest

from common.parser.parse import _parse_link, parse_text, subscription_url
from engine.xray import config as xray_config

VLESS_REALITY = ("vless://b831381d-6324-4d53-ad4f-8cda48b30811@1.2.3.4:443?type=xhttp&security=reality"
                 "&sni=example.com&fp=chrome&pbk=Z84J2IelR9ch3k8VtlVhhs5ycBUlXA7wHBWcBrjqnAw&sid=6ba8"
                 "&path=%2Fx&mode=auto#%F0%9F%87%A7%F0%9F%87%B7%20Brazil")


def test_vless_reality_xhttp():
    s = _parse_link(VLESS_REALITY)
    assert s.name == "🇧🇷 Brazil" and s.label == "VLESS / XHTTP / REALITY"
    ss = s.outbound["streamSettings"]
    assert ss["xhttpSettings"] == {"path": "/x", "mode": "auto"}
    assert ss["realitySettings"]["publicKey"].startswith("Z84J")
    assert s.outbound["settings"] == {"address": "1.2.3.4", "port": 443, "encryption": "none",
                                      "id": "b831381d-6324-4d53-ad4f-8cda48b30811"}


def _fm(text: str) -> str:
    return f"id@h.com:443?type=tcp&security=tls&fm={quote(text)}#fm"


@pytest.mark.parametrize("scheme", ["vless", "trojan"])
def test_finalmask(scheme):
    fm = {"tcp": [{"type": "fragment", "settings": {"packets": "tlshello", "length": "10-20"}}],
          "udp": [{"type": "noise", "settings": {}}], "quicParams": {"congestion": "bbr"}}
    s = _parse_link(f"{scheme}://{_fm(json.dumps(fm))}")
    assert s.outbound["streamSettings"]["finalmask"] == fm
    assert xray_config.fragment(s, 10808, 1).outbounds[0]["streamSettings"]["finalmask"] == fm


@pytest.mark.parametrize("text", ["", "{}"])
def test_finalmask_empty(text):
    assert "finalmask" not in _parse_link(f"vless://{_fm(text)}").outbound["streamSettings"]


@pytest.mark.parametrize("text", ["{", "[]", '{"tcp": {}}', '{"tcp": ["fragment"]}', '{"tcp": [{"type": "new"}]}',
                                  '{"tcp": [{"type": "noise"}]}'])
def test_finalmask_bad_skips_server(text):
    """Остальные ссылки подписки загружаются, причина — в ошибках."""
    servers, errors = parse_text(f"vless://{_fm(text)}\nvless://{_fm('')}")
    assert len(servers) == len(errors) == 1
    assert "fm" in errors[0].partition("…: ")[2]


def test_vmess_trojan_ss():
    vm = {"v": "2", "ps": "vm", "add": "h.com", "port": "443", "id": "u", "net": "ws", "path": "/w",
          "host": "h.com", "tls": "tls", "sni": "h.com"}
    s = _parse_link("vmess://" + base64.b64encode(json.dumps(vm).encode()).decode())
    assert s.outbound["streamSettings"]["wsSettings"] == {"path": "/w", "host": "h.com"}
    t = _parse_link("trojan://pass@h.com:443?sni=h.com#tr")
    assert t.outbound["streamSettings"]["security"] == "tls"
    ss = _parse_link("ss://" + base64.urlsafe_b64encode(b"aes-128-gcm:p@ss").decode() + "@h.com:8388#ss")
    assert ss.outbound["settings"] == {"address": "h.com", "port": 8388,
                                       "method": "aes-128-gcm", "password": "p@ss"}


def test_nested_settings_flattened():
    """vnext и servers из xray-JSON подписок — в нынешний вид. raw, адрес и ключ прежние: иначе после обновления
    группы потеряли бы сервер."""
    user = {"id": "u", "encryption": "none", "flow": "f"}
    flat = {"address": "h.com", "port": 443}
    obs = [{"protocol": "vless", "settings": {"vnext": [flat | {"users": [user]}]}},
           {"protocol": "http", "settings": {"servers": [flat | {"users": [{"user": "a", "pass": "b"}]}],
                                             "headers": {}}},
           {"protocol": "trojan", "settings": {"servers": [flat | {"password": "p"}]}},
           {"protocol": "socks", "settings": {"servers": [flat]}},
           {"protocol": "vless", "settings": flat | user}, {"protocol": "freedom"}]
    want = [flat | user, flat | {"user": "a", "pass": "b", "headers": {}}, flat | {"password": "p"}, flat, flat | user,
            None]
    text = json.dumps({"outbounds": obs}, sort_keys=True)
    s = parse_text(text)[0][0]
    assert [o.get("settings") for o in s.outbounds] == want
    assert (s.raw, s.address, s.port, s.key) == (text, "h.com", 443, "vless|h.com|443|u")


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
    f = xray_config.fragment(s, 10809, 7)
    assert [o["tag"] for o in f.outbounds] == ["obs-10809-7-proxy-a", "obs-10809-7-proxy-b", "obs-10809-7-direct"]
    assert f.balancers[0]["selector"] == ["obs-10809-7-proxy-"]
    assert f.balancers[0]["fallbackTag"] == "obs-10809-7-proxy-a"
    assert [r.get("outboundTag") or r.get("balancerTag") for r in f.routing_rules] == [
        "obs-10809-7-direct", "bl-10809-7-auto", "obs-10809-7-proxy-a"]  # правило для api отброшено
    assert not any("inboundTag" in r for r in f.routing_rules)   # вход задаёт сборка: хаб или inbound пинга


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


def test_tls_pin_and_insecure():
    base = "vless://u@h.com:443?type=ws&security=tls&sni=h.com"
    links = [f"{base}&pcs=AB%3ACD&vcn=h.com#a", f"{base}&allowInsecure=1#b", f"{base}&allowInsecure=1&pcs=AB#c"]
    servers, _ = parse_text("\n".join(links))
    tls = servers[0].outbound["streamSettings"]["tlsSettings"]
    assert tls["pinnedPeerCertSha256"] == "AB:CD" and tls["verifyPeerCertByName"] == "h.com"
    assert [s.name for s in servers if s.insecure_tls()] == ["b"]
    assert servers[1].insecure_tls()[0][1:] == ("h.com", 443)


def test_allow_insecure_dropped_from_fragment():
    ob = {"protocol": "vless", "settings": {"vnext": [{"address": "h.com", "port": 8443}]},
          "streamSettings": {"security": "tls", "tlsSettings": {"allowInsecure": True}}}
    s = parse_text(json.dumps({"remarks": "j", "outbounds": [ob]}))[0][0]
    assert s.insecure_tls() == [({"allowInsecure": True}, "h.com", 8443)]
    f = xray_config.fragment(s, 10808, 1)
    assert f.outbounds[0]["streamSettings"]["tlsSettings"] == {}
    assert s.config["outbounds"][0]["streamSettings"]["tlsSettings"] == {"allowInsecure": True}


def test_hysteria2():
    s = _parse_link("hy2://user%3Apass@h.com:443,20000-30000/?sni=s.com&obfs=salamander&obfs-password=x"
                    "&pinSHA256=AB#hy")
    assert (s.name, s.protocol, s.address, s.port) == ("hy", "hysteria", "h.com", 443)
    ss = s.outbound["streamSettings"]
    assert ss["hysteriaSettings"] == {"version": 2, "auth": "user:pass"}
    assert ss["tlsSettings"] == {"serverName": "s.com", "pinnedPeerCertSha256": "AB"}
    assert ss["finalmask"]["udp"][0] == {"type": "salamander", "settings": {"password": "x"}}
    assert _parse_link("hysteria2://a@[::1]#v6").port == 443


def test_wireguard():
    s = _parse_link("wireguard://cJxy%2Bk%3D@h.com:51820?publickey=2aX5%2F%3D&address=10.0.0.2%2F32,fd00::2%2F128"
                    "&reserved=1,2,3&mtu=1280#wg")
    assert (s.address, s.port, s.label) == ("h.com", 51820, "WIREGUARD")
    assert s.outbound["settings"] == {"secretKey": "cJxy+k=", "address": ["10.0.0.2/32", "fd00::2/128"],
                                      "peers": [{"publicKey": "2aX5/=", "endpoint": "h.com:51820"}],
                                      "mtu": 1280, "reserved": [1, 2, 3]}
    j = parse_text(json.dumps({"outbounds": [{"protocol": "wireguard", "settings": s.outbound["settings"]}]}))[0][0]
    assert (j.address, j.port) == ("h.com", 51820)


def test_masque_json():
    ob = {"protocol": "masque", "settings": {"address": "h.com", "port": 443}}
    s = parse_text(json.dumps({"outbounds": [{"protocol": "freedom"}, ob]}))[0][0]
    assert (s.protocol, s.address, s.port) == ("masque", "h.com", 443)
