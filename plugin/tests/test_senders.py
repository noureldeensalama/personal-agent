import json
import os

import pytest

from personal_agent import gate, senders


def _approve(monkeypatch, approved=True, seen=None):
    def transport(frame, connect_timeout, wait_timeout):
        if seen is not None:
            seen.append(frame)
        return {"type": "approval.answer", "id": frame["id"], "approved": approved}
    monkeypatch.setattr(gate, "_transport", transport)


class Recorder:
    """Stands in for every side effect: commands, the browser and the SMTP server."""

    def __init__(self, password="s3cret-pass", open_ok=True):
        self.commands = []
        self.opened = []
        self.smtp = []
        self.password = password
        self.open_ok = open_ok

    def run(self, argv, input_bytes=None, timeout=10.0):
        self.commands.append((list(argv), input_bytes))
        if argv[0] == "security":
            return (0, self.password + "\n") if self.password else (44, "")
        return 0, ""

    def open_url(self, url):
        self.opened.append(url)
        return self.open_ok

    def smtp_factory(self, host, port, use_ssl, context):
        recorder = self

        class FakeSMTP:
            def __enter__(self):
                recorder.smtp.append(("connect", host, port, use_ssl))
                return self

            def __exit__(self, *exc):
                recorder.smtp.append(("quit",))
                return False

            def starttls(self, context=None):
                recorder.smtp.append(("starttls",))

            def login(self, user, password):
                recorder.smtp.append(("login", user, password))

            def send_message(self, message):
                recorder.smtp.append(("send", message["To"], message["Subject"], message.get_content()))
        return FakeSMTP()


@pytest.fixture
def rec(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(senders, "_run", recorder.run)
    monkeypatch.setattr(senders, "_open_url", recorder.open_url)
    monkeypatch.setattr(senders, "_smtp_factory", recorder.smtp_factory)
    monkeypatch.setattr(senders, "_platform", lambda: "darwin")
    return recorder


def _smtp_file(**overrides):
    settings = {"host": "smtp.example.com", "port": 587, "username": "alex@example.com",
                "from": "Alex <alex@example.com>", "starttls": True}
    settings.update(overrides)
    path = senders.smtp_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(settings, handle)


# ---- copy + open -----------------------------------------------------------------------------------------------------

def test_copy_open_approved(monkeypatch, rec):
    seen = []
    _approve(monkeypatch, True, seen)
    result = senders.copy_open("Hello from Alex", "https://forum.example.com/t/42")
    assert result["ok"] is True
    assert rec.commands == [(["pbcopy"], "Hello from Alex".encode())]
    assert rec.opened == ["https://forum.example.com/t/42"]
    assert seen[0]["kind"] == "send.copy_open"
    assert "Hello from Alex" in seen[0]["detail"]


def test_copy_open_denied_does_nothing(monkeypatch, rec):
    _approve(monkeypatch, False)
    result = senders.copy_open("Hello", "https://example.com/")
    assert result["ok"] is False and result["approved"] is False
    assert rec.commands == [] and rec.opened == []


def test_copy_open_without_core_does_nothing(rec):
    result = senders.copy_open("Hello", "https://example.com/")
    assert result["ok"] is False
    assert rec.commands == [] and rec.opened == []


@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///etc/hosts", "example.com", "", "https://a b.com"])
def test_copy_open_refuses_bad_links_before_asking(monkeypatch, rec, url):
    seen = []
    _approve(monkeypatch, True, seen)
    assert senders.copy_open("Hello", url)["ok"] is False
    assert seen == [] and rec.commands == []


def test_copy_open_windows_clipboard(monkeypatch, rec):
    _approve(monkeypatch, True)
    monkeypatch.setattr(senders, "_platform", lambda: "win32")
    senders.copy_open("Hi", "https://example.com/")
    argv, data = rec.commands[0]
    assert argv == ["clip"] and data == "Hi".encode("utf-16")


def test_copy_open_tool_returns_json(monkeypatch, rec):
    _approve(monkeypatch, True)
    out = json.loads(senders.copy_open_tool({"text": "Hi", "url": "https://example.com/"}, session_id="s"))
    assert out["ok"] is True


# ---- email -----------------------------------------------------------------------------------------------------------

def test_email_approved_sends_with_keychain_password(monkeypatch, rec):
    _smtp_file()
    seen = []
    _approve(monkeypatch, True, seen)
    result = senders.send_email("sam@example.com", "Lunch on Friday?", "Hi Sam,\nAre you free?\nAlex")
    assert result["ok"] is True
    assert seen[0]["kind"] == "send.email"
    assert "To: sam@example.com" in seen[0]["detail"]
    assert rec.commands[0][0] == ["security", "find-generic-password", "-s", "com.personalagent.keys",
                                  "-a", "smtp:alex@example.com", "-w"]
    steps = [step[0] for step in rec.smtp]
    assert steps == ["connect", "starttls", "login", "send", "quit"]
    assert ("login", "alex@example.com", "s3cret-pass") in rec.smtp
    assert "s3cret-pass" not in json.dumps(result)


def test_email_denied_reads_no_password_and_sends_nothing(monkeypatch, rec):
    _smtp_file()
    _approve(monkeypatch, False)
    result = senders.send_email("sam@example.com", "Hi", "Body")
    assert result["ok"] is False and result["approved"] is False
    assert rec.commands == [] and rec.smtp == []


def test_email_without_core_sends_nothing(rec):
    _smtp_file()
    assert senders.send_email("sam@example.com", "Hi", "Body")["ok"] is False
    assert rec.commands == [] and rec.smtp == []


def test_email_not_set_up_asks_nobody(monkeypatch, rec):
    seen = []
    _approve(monkeypatch, True, seen)
    result = senders.send_email("sam@example.com", "Hi", "Body")
    assert result["ok"] is False and "not set up" in result["message"]
    assert seen == []
    assert senders.email_available() is False


@pytest.mark.parametrize("to", ["", "not-an-address", "sam@example.com\nBcc: x@example.com", ["a@example.com"] * 0])
def test_email_bad_recipient_asks_nobody(monkeypatch, rec, to):
    _smtp_file()
    seen = []
    _approve(monkeypatch, True, seen)
    assert senders.send_email(to, "Hi", "Body")["ok"] is False
    assert seen == []


def test_email_subject_cannot_inject_headers(monkeypatch, rec):
    _smtp_file()
    _approve(monkeypatch, True)
    senders.send_email("sam@example.com", "Hi\r\nBcc: eve@example.com", "Body")
    sent = [step for step in rec.smtp if step[0] == "send"][0]
    assert "\n" not in sent[2] and "\r" not in sent[2]


def test_email_missing_password(monkeypatch, rec):
    _smtp_file()
    _approve(monkeypatch, True)
    rec.password = ""
    result = senders.send_email("sam@example.com", "Hi", "Body")
    assert result["ok"] is False and "no SMTP password" in result["message"]
    assert rec.smtp == []


def test_email_smtps_without_starttls(monkeypatch, rec):
    _smtp_file(port=465, starttls=False)
    _approve(monkeypatch, True)
    assert senders.send_email("sam@example.com", "Hi", "Body")["ok"] is True
    assert rec.smtp[0] == ("connect", "smtp.example.com", 465, True)
    assert ("starttls",) not in rec.smtp


def test_plaintext_smtp_is_refused(monkeypatch, rec):
    _smtp_file(port=25, starttls=False)
    seen = []
    _approve(monkeypatch, True, seen)
    assert senders.send_email("sam@example.com", "Hi", "Body")["ok"] is False
    assert seen == []


def test_email_uses_keyring_off_macos(monkeypatch, rec):
    import sys
    import types
    _smtp_file()
    _approve(monkeypatch, True)
    monkeypatch.setattr(senders, "_platform", lambda: "win32")
    asked = []
    fake = types.ModuleType("keyring")
    fake.get_password = lambda service, account: asked.append((service, account)) or "pw"
    monkeypatch.setitem(sys.modules, "keyring", fake)
    assert senders.send_email("sam@example.com", "Hi", "Body")["ok"] is True
    assert asked == [("com.personalagent.keys", "smtp:alex@example.com")]
