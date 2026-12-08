import asyncio
import json
import os

import pytest

import run_node


class MemoryStore:
    def __init__(self, token=""):
        self.token = token

    def get(self):
        return self.token

    def set(self, token):
        self.token = token

    def delete(self):
        self.token = ""


@pytest.mark.parametrize("url", ["ws://127.0.0.1:47810", "ws://localhost:47810", "ws://192.168.1.20:47810",
                                 "ws://10.0.0.5:47810"])
def test_local_and_home_network_urls_are_fine(url):
    assert run_node.url_refused(url) == ""


@pytest.mark.parametrize("url,needle", [("wss://192.168.1.20:47810", "ws://"), ("ws://192.168.1.20", "ws://"),
                                        ("ws://8.8.8.8:47810", "home network"), ("ws://core.example.com:47810", "name"),
                                        ("http://127.0.0.1:47810", "ws://"), ("", "ws://")])
def test_other_urls_are_refused(url, needle):
    assert needle in run_node.url_refused(url)


def test_config_holds_no_token(tmp_path):
    path = run_node.save_config("ws://192.168.1.20:47810", "office-pc")
    assert path.startswith(str(tmp_path / "app-support"))
    saved = json.loads(open(path, encoding="utf-8").read())
    assert saved == {"url": "ws://192.168.1.20:47810", "name": "office-pc"}
    assert run_node.load_config() == saved


def test_no_config_says_how_to_pair():
    with pytest.raises(SystemExit, match="pair --code"):
        run_node.load_config()


def test_a_config_pointing_off_the_home_network_is_refused():
    run_node.save_config("ws://8.8.8.8:47810", "pc")
    with pytest.raises(SystemExit, match="home network"):
        run_node.load_config()


class FakeWS:
    def __init__(self, replies):
        self.replies, self.sent = list(replies), []

    async def recv(self):
        return json.dumps(self.replies.pop(0))

    async def send(self, data):
        self.sent.append(json.loads(data))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def test_pairing_stores_the_token_in_the_store_and_the_rest_in_the_config():
    ws = FakeWS([{"role": "system", "content": "authenticate"},
                 {"role": "system", "content": "paired", "token": "k" * 48, "name": "windows-pc"}])
    store = MemoryStore()
    out = asyncio.run(run_node.do_pair("ws://127.0.0.1:47810", "K7P2QX9M", "windows-pc", store,
                                       connect=lambda url: ws))
    assert out["name"] == "windows-pc" and store.token == "k" * 48
    with open(run_node.config_path(), encoding="utf-8") as fh:
        assert "k" * 48 not in fh.read()


def test_pair_command_refuses_a_bad_url_before_connecting(capsys):
    assert run_node.main(["pair", "--code", "X", "--url", "ws://8.8.8.8:47810"], store=MemoryStore()) == 2
    assert "home network" in capsys.readouterr().err


def test_forget_removes_token_and_config():
    run_node.save_config("ws://127.0.0.1:47810", "windows-pc")
    store = MemoryStore("k" * 48)
    assert run_node.main(["forget"], store=store) == 0
    assert store.token == "" and not os.path.exists(run_node.config_path())


def test_dpi_awareness_prefers_v2_then_falls_back():
    import types
    calls = []

    def windll(v2_ok, shcore_hr=0):
        return types.SimpleNamespace(
            user32=types.SimpleNamespace(SetProcessDpiAwarenessContext=lambda c: calls.append(("v2", c)) or v2_ok),
            shcore=types.SimpleNamespace(SetProcessDpiAwareness=lambda v: calls.append(("shcore", v)) or shcore_hr))
    assert run_node.dpi_aware(windll(1)) == "v2" and calls == [("v2", -4)]
    calls.clear()
    assert run_node.dpi_aware(windll(0)) == "shcore" and calls == [("v2", -4), ("shcore", 2)]
    assert run_node.dpi_aware(windll(0, shcore_hr=5)) == ""


def test_the_log_goes_to_app_support_and_rotates(monkeypatch):
    monkeypatch.setattr(run_node, "LOG_MAX_BYTES", 40)
    log = run_node.make_log()
    path = os.path.join(os.environ["PA_APP_SUPPORT"], "logs", "node.log")
    log("[node] windows-pc connected")
    assert "connected" in open(path, encoding="utf-8").read()
    log("[node] a second line that pushes the file over the limit")
    log("[node] third")
    assert os.path.exists(path + ".1")
