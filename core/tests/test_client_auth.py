"""client_auth: who may connect beyond loopback, device tokens, and one-time pairing codes. Synthetic data only;
nothing here binds a port or asks the network."""
import json
import os
from urllib.parse import parse_qs, urlparse

import pytest

import client_auth as ca

# An address in the range Tailscale uses, built from the range itself rather than written out.
TS = str(ca.CGNAT.network_address + 0x0005_0607)   # inside the shared range
TS_OUT = str(ca.CGNAT.broadcast_address + 1)          # the first address past the range


@pytest.fixture(autouse=True)
def _own_app_support(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "support"))
    monkeypatch.delenv("PA_CORE_TAILSCALE", raising=False)


def test_listen_hosts_default_and_home_wifi():
    assert ca.listen_hosts({}) == ["127.0.0.1"]
    assert ca.listen_hosts({"PA_CORE_HOSTS": "127.0.0.1,192.168.1.12"}) == ["127.0.0.1", "192.168.1.12"]


def test_listen_hosts_takes_a_tailscale_address_only_when_tailscale_is_on():
    with pytest.raises(ValueError):
        ca.listen_hosts({"PA_CORE_HOSTS": f"127.0.0.1, {TS}"})
    assert ca.listen_hosts({"PA_CORE_HOSTS": f"127.0.0.1, {TS}", "PA_CORE_TAILSCALE": "1"}) == ["127.0.0.1", TS]


@pytest.mark.parametrize("bad", ["0.0.0.0", "8.8.8.8", "203.0.113.9", "::", "nope"])
def test_listen_hosts_refuses_open_addresses(bad):
    with pytest.raises(ValueError):
        ca.listen_hosts({"PA_CORE_HOSTS": bad})


@pytest.mark.parametrize("ip,ok", [("127.0.0.1", True), ("::1", True), ("192.168.1.9", True), ("10.0.0.4", True),
                                   ("172.20.1.1", True), ("172.32.0.1", False), ("203.0.113.9", False),
                                   ("8.8.8.8", False), ("::ffff:192.168.1.9", True), ("", False)])
def test_peer_allowed(ip, ok):
    assert ca.peer_allowed(ip) is ok


def test_tailscale_peers_need_the_switch():
    assert ca.is_tailscale(TS) and not ca.is_tailscale(TS_OUT)
    assert ca.peer_allowed(TS) is False
    assert ca.peer_allowed(TS, {"PA_CORE_TAILSCALE": "1"}) is True
    assert ca.peer_allowed(TS_OUT, {"PA_CORE_TAILSCALE": "1"}) is False


def test_loopback():
    assert ca.is_loopback("127.0.0.1") and ca.is_loopback("::1") and ca.is_loopback("::ffff:127.0.0.1")
    assert not ca.is_loopback("192.168.1.2") and not ca.is_loopback("nope")


def test_add_and_who(tmp_path):
    path = tmp_path / "clients.json"
    token = ca.add(str(path), "desktop")
    assert len(token) == 48
    if os.name == "posix":
        assert (os.stat(path).st_mode & 0o077) == 0
    clients = ca.load(str(path))
    assert ca.who(token, "L" * 48, clients) == "desktop"
    assert ca.who("L" * 48, "L" * 48, clients) == "local"
    assert ca.who("x" * 48, "L" * 48, clients) is None
    assert ca.who(None, "L" * 48, clients) is None


def test_add_replaces_a_clients_token(tmp_path):
    path = str(tmp_path / "clients.json")
    first = ca.add(path, "phone")
    second = ca.add(path, "phone")
    assert first != second and ca.load(path) == {"phone": second}


def test_add_refuses_odd_names(tmp_path):
    with pytest.raises(ValueError):
        ca.add(str(tmp_path / "c.json"), "../x")


def test_remove_revokes(tmp_path):
    path = str(tmp_path / "clients.json")
    ca.add(path, "phone")
    assert ca.remove(path, "phone") is True
    assert ca.load(path) == {} and ca.remove(path, "phone") is False


def test_broken_file_authorises_nobody(tmp_path):
    path = tmp_path / "clients.json"
    path.write_text("{not json")
    assert ca.load(str(path)) == {}


def test_clients_live_in_app_support(tmp_path):
    assert ca.clients_path() == str(tmp_path / "support" / "clients.json")


# ---- one-time pairing codes ---------------------------------------------------------------------------------------
def test_a_code_pairs_once_and_gives_a_token(tmp_path):
    code = ca.new_pairing_code("iphone", now=1000)
    assert len(code) == ca.PAIR_CODE_LEN and code.isalnum()
    stored = (tmp_path / "support" / ca.PAIRING_FILE).read_text()
    assert code not in stored, "only a hash of the code is kept"
    if os.name == "posix":
        assert (os.stat(tmp_path / "support" / ca.PAIRING_FILE).st_mode & 0o077) == 0
    name, token = ca.redeem(code, now=1010)
    assert name == "iphone" and ca.load(ca.clients_path()) == {"iphone": token}
    assert ca.redeem(code, now=1020) is None, "a code works once"


def test_a_code_is_read_forgiving_case_and_dashes():
    code = ca.new_pairing_code("iphone", now=1000)
    assert ca.redeem(f"{code[:4].lower()}-{code[4:]}", now=1001)[0] == "iphone"


def test_an_expired_code_pairs_nobody():
    code = ca.new_pairing_code("iphone", now=1000)
    assert ca.redeem(code, now=1000 + ca.PAIR_CODE_TTL_S + 1) is None
    assert ca.load(ca.clients_path()) == {}


def test_a_new_code_replaces_the_names_old_one():
    old = ca.new_pairing_code("iphone", now=1000)
    other = ca.new_pairing_code("ipad", now=1000)
    new = ca.new_pairing_code("iphone", now=1001)
    assert ca.redeem(old, now=1002) is None
    assert ca.redeem(new, now=1003)[0] == "iphone"
    assert ca.redeem(other, now=1004)[0] == "ipad"


@pytest.mark.parametrize("bad", [None, "", " ", 7, "x" * 100])
def test_bad_input_never_raises(bad):
    assert ca.redeem(bad, now=1) is None


def test_too_many_wrong_codes_void_every_pending_one():
    code = ca.new_pairing_code("iphone", now=1000)
    for _ in range(ca.MAX_BAD_CODES):
        assert ca.redeem("WRONGWRO", now=1001) is None
    assert ca.redeem(code, now=1002) is None
    assert ca.pending_codes(now=1002) == []


def test_pending_codes_names_only():
    ca.new_pairing_code("iphone", now=1000)
    assert ca.pending_codes(now=1001) == ["iphone"]
    assert "iphone" not in json.dumps(ca.pending_codes(now=1000 + ca.PAIR_CODE_TTL_S + 5))


# ---- the pairing link ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("host", ["192.168.1.20", "10.0.0.4", "172.16.3.3"])
def test_pair_host_ok(host):
    assert ca.pair_host(host) == host


@pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "localhost", "127.0.0.1", "my-mac.local", "", "a b",
                                  "1.2.3.4.5", TS])
def test_pair_host_refused(host):
    with pytest.raises(ValueError):
        ca.pair_host(host)


def test_pair_host_takes_tailscale_only_when_on():
    assert ca.pair_host(TS, {"PA_CORE_TAILSCALE": "1"}) == TS


def test_pair_link_holds_only_host_port_and_code():
    parts = urlparse(ca.pair_link("192.168.1.20", 47810, "ABCD2345"))
    assert parts.scheme == "personalagent" and parts.netloc == "pair"
    assert parse_qs(parts.query) == {"host": ["192.168.1.20"], "port": ["47810"], "code": ["ABCD2345"]}


def test_pair_prints_a_code_link_and_qr_and_no_token(tmp_path, capsys):
    out_file = tmp_path / "pair.svg"
    assert ca.main(["pair", "iphone", "--host", "192.168.1.20", "--qr", str(out_file)]) == 0
    out = capsys.readouterr().out
    assert "personalagent://pair?host=192.168.1.20&port=47810&code=" in out
    assert "▀" in out                                   # the terminal QR
    assert out_file.read_text().startswith("<svg")
    assert ca.load(ca.clients_path()) == {}, "no token exists until the phone redeems the code"
    assert ca.pending_codes() == ["iphone"]


def test_pair_refuses_a_public_host_and_changes_nothing(capsys):
    assert ca.main(["pair", "iphone", "--host", "8.8.8.8"]) == 2
    assert ca.pending_codes() == []
    assert "personalagent://" not in capsys.readouterr().out


def test_default_host_is_the_home_wifi_and_tailscale_only_when_on(monkeypatch):
    monkeypatch.setattr(ca, "_home_ip", lambda: "192.168.1.5")
    assert ca.default_host() == "192.168.1.5"
    monkeypatch.setattr(ca, "_home_ip", lambda: "")
    assert ca._tailscale_ip() == "" and ca.default_host() == ""


def test_remove_on_the_command_line(capsys):
    ca.add(ca.clients_path(), "iphone")
    assert ca.main(["remove", "iphone"]) == 0
    assert ca.load(ca.clients_path()) == {}
    assert ca.main(["remove", "iphone"]) == 1


def test_pair_with_no_address_asks_for_host(monkeypatch, capsys):
    monkeypatch.setattr(ca, "default_host", lambda: "")
    assert ca.main(["pair", "iphone"]) == 2
    assert "--host" in capsys.readouterr().out


def test_tailscale_ip_reads_the_cli_only_when_on(monkeypatch):
    class Done:
        stdout = f"{TS}\nfd7a::1\n"
    monkeypatch.setattr(ca.subprocess, "run", lambda *a, **k: Done())
    monkeypatch.setattr(ca.shutil, "which", lambda name: "/usr/local/bin/tailscale")
    assert ca._tailscale_ip() == ""
    monkeypatch.setenv("PA_CORE_TAILSCALE", "1")
    assert ca._tailscale_ip() == TS


def test_remove_drops_the_clients_push_devices(tmp_path, capsys):
    path = ca.clients_path()
    ca.add(path, "iphone")
    ca.add(path, "desktop")
    state = tmp_path / "support" / "state"
    state.mkdir(parents=True, exist_ok=True)
    devices = state / "push-devices.json"
    devices.write_text(json.dumps({"iphone": {"token": "ab" * 32, "env": "development", "updated_at": 1},
                                   "ipad": {"token": "cd" * 32, "env": "production", "updated_at": 1}}))
    assert ca.main(["remove", "iphone"]) == 0
    assert set(ca.load(path)) == {"desktop"}
    assert set(json.loads(devices.read_text())) == {"ipad"}


def test_pair_on_a_terminal_that_cannot_draw_still_prints_the_link(monkeypatch):
    import io
    import sys
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", errors="strict", write_through=True))
    assert ca.main(["pair", "iphone", "--host", "192.168.1.20"]) == 0
    out = raw.getvalue().decode("cp1252")
    assert "personalagent://pair?host=192.168.1.20&port=47810&code=" in out
    assert "--qr FILE.png" in out


def test_pair_refuses_an_odd_name_plainly(capsys):
    assert ca.main(["pair", "../x", "--host", "192.168.1.20"]) == 2
    assert "Not paired" in capsys.readouterr().out


@pytest.mark.skipif(os.name != "posix", reason="file modes")
def test_pair_writes_a_private_png_under_run(tmp_path, capsys):
    import stat
    import qr
    assert ca.main(["pair", "iphone", "--host", "192.168.1.20"]) == 0
    out = capsys.readouterr().out
    png = tmp_path / "support" / "run" / "pair-iphone.png"
    assert png.read_bytes().startswith(b"\x89PNG")
    assert stat.S_IMODE(png.stat().st_mode) == 0o600
    assert stat.S_IMODE(png.parent.stat().st_mode) == 0o700
    link = next(line for line in out.splitlines() if line.startswith("personalagent://"))
    assert png.read_bytes() == qr.render(qr.encode(link), "png")
