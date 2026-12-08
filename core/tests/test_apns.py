"""Optional push to the iPhone app (apns.py): the user's own key in <app support>/apns.json, devices, the ES256 JWT,
the payload, the HTTP/2 call through a fake transport, 410 drops a phone, every failure is False, never a raise.
Nothing here reaches Apple or starts curl."""
import json
import time

import pytest

jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

import apns  # noqa: E402

TOKEN = "ab" * 32
TOKEN2 = "cd" * 32


def _key_file(path):
    key = ec.generate_private_key(ec.SECP256R1())
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    path.chmod(0o600)
    return key


@pytest.fixture
def state(tmp_path, monkeypatch):
    support = tmp_path / "support"
    folder = support / "state"
    folder.mkdir(parents=True)
    monkeypatch.setenv("PA_APP_SUPPORT", str(support))
    monkeypatch.setenv("PA_PHONE", "1")
    monkeypatch.setenv("PA_AGENT_NAME", "Robin")
    key = _key_file(tmp_path / "AuthKey_ABC123DEFG.p8")
    (support / "apns.json").write_text(json.dumps({"key_id": "ABC123DEFG", "team_id": "TEAM123456",
                                                    "key_path": str(tmp_path / "AuthKey_ABC123DEFG.p8")}))
    apns.reset()
    yield {"support": support, "folder": folder, "public": key.public_key()}
    apns.reset()


class Fake:
    def __init__(self, answers=None):
        self.calls = []
        self.answers = list(answers or [])

    def __call__(self, url, headers, body):
        self.calls.append({"url": url, "headers": dict(headers), "body": json.loads(body)})
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return 200, b""


@pytest.fixture
def fake(monkeypatch):
    transport = Fake()
    monkeypatch.setattr(apns, "TRANSPORT", transport)
    return transport


# ---- devices ------------------------------------------------------------------------------------------------------
def test_register_keeps_one_phone_per_client(state):
    apns.register("iphone", TOKEN.upper(), "development", now=100)
    apns.register("iphone", TOKEN2, "production", now=200)
    data = json.loads((state["folder"] / "push-devices.json").read_text())
    assert data == {"iphone": {"token": TOKEN2, "env": "production", "updated_at": 200}}


@pytest.mark.parametrize("token,env", [("zz" * 32, "development"), ("ab", "development"), ("", "production"),
                                       (TOKEN, "staging"), ("ab/../" * 12, "production")])
def test_register_refuses_bad_tokens_and_envs(state, token, env):
    with pytest.raises(ValueError):
        apns.register("iphone", token, env)
    assert apns.devices() == {}


def test_one_token_lives_under_one_name(state):
    apns.register("iphone", TOKEN, "development")
    apns.register("phone", TOKEN, "development")
    assert set(apns.devices()) == {"phone"}


def test_forget(state):
    apns.register("iphone", TOKEN, "development")
    assert apns.forget("iphone") is True and apns.devices() == {}
    assert apns.forget("iphone") is False


# ---- the user's key and the JWT -----------------------------------------------------------------------------------
def test_config_reads_the_users_apns_json(state, tmp_path):
    assert apns.config_path() == str(state["support"] / "apns.json")
    assert apns.config() == {"key_id": "ABC123DEFG", "team_id": "TEAM123456",
                             "key_path": str(tmp_path / "AuthKey_ABC123DEFG.p8"), "topic": "com.personalagent.app",
                             "env": ""}


def test_a_relative_key_path_is_read_from_app_support_and_topic_can_be_changed(state):
    _key_file(state["support"] / "MyKey.p8")
    (state["support"] / "apns.json").write_text(json.dumps({"key_id": "K", "team_id": "T", "key_path": "MyKey.p8",
                                                             "topic": "com.example.myapp", "env": "production"}))
    cfg = apns.config()
    assert cfg["key_path"] == str(state["support"] / "MyKey.p8")
    assert cfg["topic"] == "com.example.myapp" and cfg["env"] == "production"


@pytest.mark.parametrize("data", [{"team_id": "T"}, {"key_id": "K"}, {"key_id": "", "team_id": "T", "key_path": "x"}])
def test_a_half_filled_json_is_not_set_up(state, data):
    (state["support"] / "apns.json").write_text(json.dumps(data))
    assert apns.config() is None
    assert apns.why_off().startswith("not set up")


def test_jwt_is_es256_with_kid_and_team_and_is_cached_50_minutes(state):
    cfg = apns.config()
    first = apns.provider_token(cfg, now=1000)
    head = jwt.get_unverified_header(first)
    assert head["alg"] == "ES256" and head["kid"] == "ABC123DEFG"
    claims = jwt.decode(first, state["public"], algorithms=["ES256"], options={"verify_iat": False})
    assert claims == {"iss": "TEAM123456", "iat": 1000}
    assert apns.provider_token(cfg, now=1000 + 49 * 60) == first
    assert apns.provider_token(cfg, now=1000 + 51 * 60) != first


# ---- off, and why -------------------------------------------------------------------------------------------------
def test_off_without_apns_json(state, fake):
    (state["support"] / "apns.json").unlink()
    apns.register("iphone", TOKEN, "development")
    assert apns.why_off() == "not set up (no apns.json)"
    assert apns.push("hello") is False and fake.calls == []


def test_off_without_an_http2_client(state, monkeypatch):
    monkeypatch.setattr(apns, "TRANSPORT", None)
    monkeypatch.setattr(apns, "_default_transport", lambda: None)
    apns.register("iphone", TOKEN, "development")
    assert apns.why_off() == apns.NO_H2
    assert apns.push("hello") is False


def test_off_without_a_phone_or_a_key(state, fake, tmp_path):
    assert apns.why_off() == "no phone registered"
    apns.register("iphone", TOKEN, "development")
    (tmp_path / "AuthKey_ABC123DEFG.p8").unlink()
    assert apns.why_off().startswith("push off: the key file is missing")
    assert apns.push("hello") is False and fake.calls == []


def test_phone_off_keeps_quiet(state, fake, monkeypatch):
    apns.register("iphone", TOKEN, "development")
    monkeypatch.setenv("PA_PHONE", "0")
    assert apns.push("hello") is False and fake.calls == []


# ---- the call -----------------------------------------------------------------------------------------------------
def test_push_goes_to_each_phone_on_its_own_apns(state, fake):
    apns.register("iphone", TOKEN, "development")
    apns.register("ipad", TOKEN2, "production")
    assert apns.push("Task finished: research", kind="task", now=5000) is True
    urls = sorted(c["url"] for c in fake.calls)
    assert urls == [f"https://api.push.apple.com/3/device/{TOKEN2}",
                    f"https://api.sandbox.push.apple.com/3/device/{TOKEN}"]
    head = fake.calls[0]["headers"]
    assert head["apns-topic"] == "com.personalagent.app" and head["apns-push-type"] == "alert"
    assert head["authorization"].startswith("bearer ") and head["apns-priority"] == "10"
    assert 0 < len(head["apns-collapse-id"].encode()) <= 64
    body = fake.calls[0]["body"]
    assert body["aps"]["alert"] == {"title": "Task finished: research"}
    assert "card" not in body, "no card id unless the core kept one"
    assert body["aps"]["category"] == "DONE" and body["section"] == "activity"
    assert body["aps"]["sound"] == "default"
    assert apns.STATUS["last_ok"] > 0


def test_a_message_with_no_headline_is_titled_with_the_agents_name(state, fake):
    apns.register("iphone", TOKEN, "development")
    assert apns.push("   ", kind="task") is True
    assert fake.calls[0]["body"]["aps"]["alert"]["title"] == "Robin"


def test_a_quiet_message_makes_no_sound(state, fake):
    apns.register("iphone", TOKEN, "development")
    apns.push("note", silent=True)
    body, head = fake.calls[0]["body"], fake.calls[0]["headers"]
    assert "sound" not in body["aps"] and body["aps"]["interruption-level"] == "passive"
    assert head["apns-priority"] == "5"


def test_kind_comes_from_the_phone_rule_when_not_given(state, fake):
    apns.register("iphone", TOKEN, "development")
    mark = apns.KIND.set("reply")
    try:
        apns.push("Here is the answer")
    finally:
        apns.KIND.reset(mark)
    assert fake.calls[0]["body"]["section"] == "chat" and fake.calls[0]["body"]["kind"] == "reply"


@pytest.mark.parametrize("buttons,category,section", [
    ([[("✅ Approve", "approve", "ok:1"), ("❌ Deny", "deny", "ok:1")]], "APPROVAL", "needsYou"),
    ([[("⏹ Stop", "stop", "s:all")]], "STOP", "status"),
    ([[("Open", "open", "x")]], "DONE", "activity"),
    (None, "DONE", "activity"),
])
def test_category_and_section_from_the_buttons(buttons, category, section):
    assert apns.category_of("task", buttons) == category
    assert apns.section_of("task", category) == section


def test_wire_category_acts_only_on_what_it_knows():
    buttons = [[("✅ Approve", "approve", "ok:1"), ("❌ Deny", "deny", "ok:1")]]
    assert apns.wire_category("approval", buttons, {"target": "appr:t-1:a1"}) == (
        "APPROVAL_ACT", {"target": "appr:t-1:a1"})
    assert apns.wire_category("approval", buttons, None) == ("APPROVAL", {})
    assert apns.wire_category("reminder", None, {"target": "17", "minutes": 30}) == (
        "REMINDER", {"target": "17", "minutes": 30})
    assert apns.wire_category("reminder", None, {"target": "17", "minutes": 10 ** 6}) == ("REMINDER", {"target": "17"})


def test_collapse_id_is_per_situation():
    a = apns.collapse_id("task", "DONE", "10 files done\n1. a", None)
    b = apns.collapse_id("task", "DONE", "12 files done\n1. b", None)
    c = apns.collapse_id("task", "DONE", "3 notes saved", None)
    assert a == b != c
    one = apns.collapse_id("approval", "APPROVAL", "x", [[("A", "approve", "ok:1")]])
    two = apns.collapse_id("approval", "APPROVAL", "x", [[("A", "approve", "ok:2")]])
    assert one != two and all(len(i.encode()) <= 64 for i in (a, c, one))


def test_payload_stays_under_4kb_with_long_arabic_and_html(state):
    text = "<b>مرحبا</b> " + "مرحبا بك في " * 2000
    body = apns.payload(text, kind="reply")
    assert len(body) <= 4096
    alert = json.loads(body)["aps"]["alert"]
    assert "<b>" not in alert["title"] and alert["title"].startswith("مرحبا")
    assert len(alert["title"]) <= 60 and len(alert.get("body", "")) <= apns.ALERT_BODY_MAX


# ---- the message's shape ------------------------------------------------------------------------------------------
REPORT = ("<b>⚠️ Backup 0 of 1 done</b>\n<b>1</b> left over: #<b>2847</b> disk moved\n<blockquote expandable>#2847 "
          "didn't finish: the drive was unplugged.</blockquote>")


def test_the_alert_is_the_headline_and_the_detail_never_the_whole_text(state):
    data = json.loads(apns.payload(REPORT, kind="task"))
    assert data["aps"]["alert"] == {"title": "Backup 0 of 1 done", "body": "1 left over: #2847 disk moved"}


def test_with_no_detail_the_body_is_the_next_line():
    shaped = {"headline": "Check", "detail": "", "body": "🩺 Check\n⚠️ Needs you: drive unplugged", "buttons": []}
    card = dict(shaped, id="m-0123456789ab")
    data = json.loads(apns.payload("<b>🩺 Check</b>\n⚠️ Needs you: drive unplugged", kind="alarm", card=card))
    assert data["aps"]["alert"] == {"title": "Check", "body": "Needs you: drive unplugged"}


def test_a_kept_card_rides_as_its_id_and_its_words(state):
    card = {"id": "m-0123456789ab", "headline": "Saving notes now", "detail": "x" * 400, "body": "b", "buttons": []}
    data = json.loads(apns.payload("Saving #2807 notes now.", kind="reply", card=card))
    assert data["card"] == "m-0123456789ab"
    assert data["aps"]["alert"]["title"] == "Saving notes now"
    assert len(data["aps"]["alert"]["body"]) <= apns.ALERT_BODY_MAX == 178
    assert data["aps"]["alert"]["body"].endswith("…")


def test_the_card_changes_no_category_section_kind_or_collapse(state):
    buttons = [[("✅ Approve", "approve", "ok:1"), ("❌ Deny", "deny", "ok:1")]]
    plain = json.loads(apns.payload("The task needs your OK to run this: ls", kind="approval", buttons=buttons))
    card = {"id": "m-0123456789ab", "headline": "h", "detail": "d", "body": "b", "buttons": []}
    kept = json.loads(apns.payload("The task needs your OK to run this: ls", kind="approval", buttons=buttons,
                                   card=card))
    for key in ("section", "kind"):
        assert kept[key] == plain[key]
    for key in ("category", "thread-id", "interruption-level", "sound"):
        assert kept["aps"][key] == plain["aps"][key]


def test_push_sends_the_card_id(state, fake):
    apns.register("iphone", TOKEN, "development")
    card = {"id": "m-abcdefabcdef", "headline": "Task finished", "detail": "research", "body": "", "buttons": []}
    assert apns.push("Task finished: research", kind="task", card=card) is True
    sent = fake.calls[0]["body"]
    assert sent["card"] == "m-abcdefabcdef" and sent["aps"]["alert"] == {"title": "Task finished", "body": "research"}
    assert fake.calls[0]["headers"]["apns-collapse-id"] == apns.collapse_id("task", "DONE", "Task finished: research",
                                                                            None)


def test_gone_phone_is_dropped_and_nothing_counts_as_sent(state, fake):
    apns.register("iphone", TOKEN, "production")
    fake.answers = [(410, b'{"reason":"Unregistered"}')]
    assert apns.push("hello") is False
    assert apns.devices() == {}
    assert "Unregistered" in apns.STATUS["last_error"]


def test_a_refused_push_is_false_and_keeps_the_phone(state, fake):
    apns.register("iphone", TOKEN, "production")
    fake.answers = [(400, b'{"reason":"BadDeviceToken"}')]
    assert apns.push("hello") is False
    assert "iphone" in apns.devices()


def test_an_expired_provider_token_is_made_again_once(state, fake):
    apns.register("iphone", TOKEN, "production")
    fake.answers = [(403, b'{"reason":"ExpiredProviderToken"}'), (200, b"")]
    assert apns.push("hello", now=time.time()) is True
    assert len(fake.calls) == 2


def test_a_broken_transport_never_raises(state, fake):
    apns.register("iphone", TOKEN, "production")
    fake.answers = [OSError("network down")]
    assert apns.push("hello") is False
    assert "network down" in apns.STATUS["last_error"]


def test_one_phone_taking_it_is_enough(state, fake):
    apns.register("iphone", TOKEN, "production")
    apns.register("old", TOKEN2, "production")
    fake.answers = [(200, b""), (410, b'{"reason":"Unregistered"}')]
    assert apns.push("hello") is True
    assert len(apns.devices()) == 1


def test_the_host_follows_each_phones_own_build_never_the_json(state, fake):
    """A debug build's device token only works on the sandbox, a TestFlight one only on production."""
    data = json.loads((state["support"] / "apns.json").read_text())
    (state["support"] / "apns.json").write_text(json.dumps(dict(data, env="production")))
    apns.register("iphone", TOKEN, "development")
    assert apns.push("hello") is True
    assert fake.calls[0]["url"] == f"https://api.sandbox.push.apple.com/3/device/{TOKEN}"


# ---- health -------------------------------------------------------------------------------------------------------
def test_health_rows(state, fake, monkeypatch):
    (state["support"] / "apns.json").rename(state["support"] / "apns.off")
    row = apns.health()
    assert row["name"] == "push" and row["ok"] is True and row["detail"].startswith("off")
    (state["support"] / "apns.off").rename(state["support"] / "apns.json")
    assert apns.health() == {"name": "push", "ok": True, "detail": "on, no phone registered yet"}
    apns.register("iphone", TOKEN, "production")
    assert apns.health()["detail"] == "on: 1 phone, nothing sent yet"
    apns.push("hello")
    assert apns.health()["ok"] is True and "last sent" in apns.health()["detail"]
    fake.answers = [(500, b'{"reason":"InternalServerError"}')]
    apns.push("again", now=time.time() + 5)
    assert apns.health()["ok"] is False and "InternalServerError" in apns.health()["detail"]
    monkeypatch.setattr(apns, "TRANSPORT", None)
    monkeypatch.setattr(apns, "_default_transport", lambda: None)
    assert apns.health() == {"name": "push", "ok": False, "detail": apns.NO_H2}


# ---- HTTP/2 through curl, faked: no process is started ------------------------------------------------------------
class _Done:
    def __init__(self, out=b"", code=0, err=b""):
        self.stdout, self.returncode, self.stderr = out, code, err


def test_curl_carries_the_jwt_and_device_token_on_stdin_never_in_argv(monkeypatch):
    seen = {}

    def run(argv, input=None, **kw):
        seen["argv"], seen["input"] = argv, input
        return _Done(b'{"reason":"BadDeviceToken"}\n400')
    monkeypatch.setattr(apns.subprocess, "run", run)
    url = f"https://api.sandbox.push.apple.com/3/device/{TOKEN}"
    status, raw = apns._curl_post(url, {"authorization": "bearer SECRET.JWT.X", "apns-topic": "t"},
                                  json.dumps({"aps": {"alert": {"body": 'say "hi" \\ back\nok'}}}).encode(),
                                  exe="/usr/bin/curl")
    assert status == 400 and json.loads(raw) == {"reason": "BadDeviceToken"}
    assert not any("SECRET" in a or TOKEN in a for a in seen["argv"])
    config = seen["input"].decode()
    assert 'header = "authorization: bearer SECRET.JWT.X"' in config and f'url = "{url}"' in config
    assert "http2" in config.split("\n")


def test_curl_is_used_only_when_it_speaks_http2(monkeypatch):
    monkeypatch.setattr(apns.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(apns, "_curl_exe", lambda: "/usr/bin/curl")
    apns.reset()
    assert apns._default_transport() is apns._curl_post
    monkeypatch.setattr(apns, "_curl_exe", lambda: "")
    apns.reset()
    assert apns._default_transport() is None


def test_curl_exe_needs_the_http2_feature(monkeypatch):
    monkeypatch.setattr(apns.os.path, "isfile", lambda p: True)
    monkeypatch.setattr(apns.subprocess, "run", lambda *a, **k: _Done(b"Features: alt-svc IPv6 HTTP2 SSL\n"))
    apns._CURL.clear()
    assert apns._curl_exe() == apns.CURL
    monkeypatch.setattr(apns.subprocess, "run", lambda *a, **k: _Done(b"Features: IPv6 SSL\n"))
    apns._CURL.clear()
    assert apns._curl_exe() == ""
    apns._CURL.clear()


def test_a_curl_failure_is_an_error_without_the_token(monkeypatch):
    monkeypatch.setattr(apns.subprocess, "run", lambda *a, **k: _Done(b"", 6, b"curl: (6) Could not resolve host"))
    with pytest.raises(OSError) as err:
        apns._curl_post(f"https://api.push.apple.com/3/device/{TOKEN}", {"authorization": "bearer J"}, b"{}",
                        exe="/usr/bin/curl")
    assert TOKEN not in str(err.value) and "bearer" not in str(err.value)


# ---- the test push command ------------------------------------------------------------------------------------------
def test_push_test_sends_one_harmless_push_and_prints_status_never_secrets(state, fake, capsys):
    apns.register("iphone", TOKEN, "development")
    fake.answers = [(200, b"")]
    assert apns.main(["test"]) == 0
    out = capsys.readouterr().out
    call = fake.calls[0]
    assert call["body"]["aps"]["alert"]["title"] == apns.TEST_TEXT
    assert call["body"]["aps"]["category"] == "DONE", "no buttons: nothing on it can act"
    assert "iphone" in out and "200" in out and "api.sandbox.push.apple.com" in out
    jwt_sent = call["headers"]["authorization"].split()[1]
    assert jwt_sent not in out and TOKEN not in out and "BEGIN PRIVATE KEY" not in out


def test_push_test_says_apples_reason(state, fake, capsys):
    apns.register("iphone", TOKEN, "development")
    fake.answers = [(400, b'{"reason":"BadDeviceToken"}')]
    assert apns.main(["test", "iphone"]) == 1
    out = capsys.readouterr().out
    assert "400" in out and "BadDeviceToken" in out


def test_push_test_ignores_the_quiet_switch(state, fake, monkeypatch):
    apns.register("iphone", TOKEN, "development")
    monkeypatch.setenv("PA_PHONE", "0")
    assert apns.main(["test"]) == 0 and len(fake.calls) == 1


def test_push_test_without_a_key_or_phone_says_what_to_do(state, fake, capsys):
    data = (state["support"] / "apns.json").read_text()
    (state["support"] / "apns.json").unlink()
    assert apns.main(["test"]) == 2
    assert "apns.json" in capsys.readouterr().out
    (state["support"] / "apns.json").write_text(data)
    assert apns.main(["test"]) == 2
    assert "no phone" in capsys.readouterr().out.lower()
    apns.register("iphone", TOKEN, "development")
    assert apns.main(["test", "ipad"]) == 2 and fake.calls == []


def test_push_test_warns_when_the_key_is_readable_by_others(state, tmp_path, fake, capsys):
    (tmp_path / "AuthKey_ABC123DEFG.p8").chmod(0o644)
    apns.register("iphone", TOKEN, "development")
    apns.main(["test"])
    assert "chmod 600" in capsys.readouterr().out


def test_a_text_that_cannot_be_shaped_still_pushes_its_first_line(monkeypatch):
    import msg_shape

    def broken(*a, **kw):
        raise ValueError("no")
    monkeypatch.setattr(msg_shape, "shape", broken)
    data = json.loads(apns.payload("<b>Task finished</b>\nresearch", kind="task"))
    assert data["aps"]["alert"] == {"title": "Task finished", "body": "research"}


def test_a_resent_one_liner_never_repeats_its_title_as_the_body():
    text = "(Couldn't reach your phone at 10:20; here it is now.)\nStopped; what was left is back in the queue."
    alert = json.loads(apns.payload(text, kind="task"))["aps"]["alert"]
    assert alert == {"title": "Stopped; what was left is back in the queue"}


def test_a_report_head_over_one_sentence_never_repeats_it():
    alert = json.loads(apns.payload("📡 Report · 09:04\nThe backup finished cleanly.", kind="job_alert"))["aps"]["alert"]
    assert alert == {"title": "The backup finished cleanly"}
