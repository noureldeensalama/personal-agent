"""`mac`: whole intentions in native Mac apps in one call (personal_agent/mac.py). Background first, the foreground
only after the user's hands are still, their front app put back, the approval/window/secure guards, and one `FAILED:`
line on a miss. Nothing here touches the real Mac: every command goes through mac._run, which tests/mac_fake.py stands
in for, and every approval goes to a fake gate."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mac_fake import NOOP, NOTES, SAFARI, FakeMac, el, win  # noqa: E402

from personal_agent import gate, mac  # noqa: E402

PREVIEW = win("Preview", 11, 110, "report.pdf", z=5)
MAIL = win("Mail", 12, 120, "New Message", z=4)
WHATSAPP = win("WhatsApp", 13, 130, "Chats", z=2)
TEXTEDIT = win("TextEdit", 14, 140, "Untitled", z=1)


def preview_elements():
    return [el("AXButton", "Export", token="t-export"), el("AXButton", "Share", token="t-share"),
            el("AXTextField", "File name", value="", token="t-name"), el("AXStaticText", "Page 1 of 3", token="t-page"),
            el("AXCheckBox", "Hide extension", value="1", token="t-hide"), el("AXButton", "Save", token="t-save"),
            el("AXTextArea", "", value="The quarterly report.\nRevenue is up.", token="t-body")]


@pytest.fixture
def approvals(monkeypatch):
    """The core's approval gate, faked: `answer` is what the user taps; `asked` is every card shown."""
    state = {"answer": False, "asked": []}

    def ask(kind, summary, detail="", **_kw):
        state["asked"].append((kind, summary, detail))
        return gate.Decision(bool(state["answer"]), "" if state["answer"] else "denied")
    monkeypatch.setattr(gate, "request_approval", ask)
    return state


@pytest.fixture
def fake(monkeypatch, tmp_path, approvals):
    monkeypatch.setattr(mac, "_APPROVED", set())              # no approval carried over from another test
    monkeypatch.setattr(mac, "_OWN_INPUT", [0.0])             # no own input stamped by another test
    monkeypatch.setattr(mac, "_menus_path", lambda: str(tmp_path / "mac-menus.json"))
    f = FakeMac(windows=[SAFARI, NOTES, PREVIEW, MAIL, WHATSAPP, TEXTEDIT],
                elements={110: preview_elements(),
                          120: [el("AXButton", "Send", token="t-send"), el("AXTextField", "Subject", value="", token="t-subj")],
                          130: [el("AXTextArea", "Message", value="", token="t-msg")],
                          70: [el("AXStaticText", "Milk, eggs", token="t-note")]})
    return f.install(monkeypatch, mac)


def failed(call, *args, **kw):
    with pytest.raises(mac.MacError) as caught:
        call(*args, **kw)
    return caught.value


# ---- the driver seam ----------------------------------------------------------------------------------------------

def test_a_dead_daemon_is_started_once_and_the_call_repeated(fake):
    fake.running = False

    def status_then_up(args):
        fake.running = True
        return None
    fake.driver["list_windows"] = status_then_up
    assert mac.driver("list_windows")["windows"]
    assert fake.spawned == [["cua-driver", "serve"]]


def test_a_timed_out_action_is_never_repeated_but_a_read_is(fake):
    fake.driver["click"] = "TIMEOUT"
    with pytest.raises(mac.MacError, match="timed out"):
        mac.driver("click", {"pid": 1})
    assert fake.tools().count("click") == 1
    answers = iter(["TIMEOUT", {"windows": []}])
    fake.driver["list_windows"] = lambda args: next(answers)
    assert mac.driver("list_windows") == {"windows": []}


# ---- apps, open, hide, quit ---------------------------------------------------------------------------------------

def test_apps_lists_running_apps_their_windows_and_the_front_one(fake):
    out = mac.apps()
    assert out["front"] == "Safari" and "Safari (front)" in out["say"] and '"Shopping"' in out["say"]
    assert [a["name"] for a in out["apps"]][:2] == ["Safari", "Notes"]
    assert "click" not in fake.tools() and fake.front == 5


def test_installed_apps_are_listed_on_request(fake, monkeypatch, tmp_path, capsys):
    """The installed apps are too many to ride in every turn: `mac apps --installed` lists them on request."""
    apps, system = tmp_path / "Applications", tmp_path / "System"
    for folder, names in ((apps, ["Notion.app", "Safari.app", "Example Uninstaller.app", "readme.txt"]),
                          (system, ["Notes.app", "Notion.app"])):
        folder.mkdir()
        for name in names:
            (folder / name).mkdir()
    monkeypatch.setattr(mac, "APP_FOLDERS", (str(apps), str(system), str(tmp_path / "missing")))
    out = mac.installed_apps()
    assert out["apps"] == ["Notes", "Notion", "Safari"]
    assert out["say"] == "installed: Notes, Notion, Safari"
    assert mac.main(["apps", "--installed"]) == 0
    assert capsys.readouterr().out.strip() == "installed: Notes, Notion, Safari"


def test_open_starts_the_app_and_hide_keeps_it_out_of_the_way(fake):
    assert mac.open_app("Notes")["say"] == "opened Notes"
    assert fake.of("sh")[-1][1] == ["open", "-a", "Notes"]
    assert "hidden" in mac.open_app("Notes", hide=True)["say"]
    assert fake.of("sh")[-1][1] == ["open", "-g", "-j", "-a", "Notes"]
    fake.sh["open"] = (1, "", "Unable to find application named 'Nope'")
    assert "no app called Nope" in failed(mac.open_app, "Nope").line()


def test_no_such_app_points_at_the_installed_list(fake):
    fake.sh["open"] = (1, "", "Unable to find application named 'Nope'")
    assert "`mac apps --installed`" in failed(mac.open_app, "Nope").line()


def test_open_returns_once_the_apps_window_is_up_so_the_next_call_finds_it(fake):
    looks = []

    def launching(args):
        looks.append(1)
        if len(looks) == 3:
            fake.windows.append(win("Pages", 30, 300, "Untitled"))
        return None
    fake.driver["list_windows"] = launching
    assert mac.open_app("Pages")["say"] == "opened Pages" and len(looks) == 3 and fake.slept == [0.3, 0.3]
    looks.clear()
    fake.slept.clear()
    out = mac.open_app("Ghost")                                   # an app that never shows a window is still opened
    assert out["say"] == "opened Ghost (no window yet)" and sum(fake.slept) <= mac.OPEN_WAIT + 0.3
    before = fake.tools().count("list_windows")
    mac.open_app("Notes", hide=True)
    assert fake.tools().count("list_windows") == before           # a hidden start is not waited for


@pytest.mark.parametrize("own", ["Personal Agent", "Juniper"])
def test_front_means_the_users_app_when_the_agents_own_window_has_the_focus(fake, monkeypatch, own):
    monkeypatch.setenv("PA_AGENT_NAME", "Juniper")
    fake.windows.append(win(own, 40, 400, own, z=99))
    fake.front = 40
    assert mac.resolve("front")["name"] == "Safari"               # the top window that is not the agent's own
    assert mac.screen()["say"].startswith('front: Safari — "Example Corp"')


def test_a_control_that_deletes_needs_approval_too(fake, approvals):
    fake.elements[110] += [el("AXButton", "Delete Immediately…", token="t-del")]
    refused = failed(mac.click, "Preview", "Delete Immediately")
    assert isinstance(refused, mac.Refused) and "click" not in fake.tools() and "deletes" in refused.line()
    assert approvals["asked"][0][0] == "mac.destroy" and "Delete Immediately" in approvals["asked"][0][1]
    assert isinstance(failed(mac.menu, "Preview", "File > Move to Trash"), mac.Refused)
    assert isinstance(failed(mac.do, "Preview", [["click", "Export"], ["click", "Erase All"]]), mac.Refused)
    assert "click" not in fake.tools() and "invoke_menu" not in fake.tools()
    approvals["answer"] = True
    assert mac.click("Preview", "Delete Immediately")["delivery"] == "ax"
    approvals["answer"] = False
    approvals["asked"].clear()
    for harmless in ("Remove Background", "Clear Search", "Reset Zoom"):          # not every such word is a delete
        fake.elements[110] += [el("AXButton", harmless, token="t-" + harmless)]
        assert mac.click("Preview", harmless)["delivery"] == "ax"
    assert approvals["asked"] == []


def test_quit_needs_approval_and_goes_through_when_given(fake, approvals):
    refused = failed(mac.quit, "Notes")
    assert isinstance(refused, mac.Refused) and "quit" not in fake.scripts()
    assert approvals["asked"] == [("mac.window", "Allow: quit Notes?", "quit Notes")]
    out = mac.quit("Notes", authority=("window",))
    assert out["say"] == "quit Notes" and fake.of("osa", "quit")[0][2][:3] == ["7", "Notes", "ask"]


def test_quit_with_unsaved_changes_asks_first(fake):
    fake.osa["unsaved"] = "Untitled\n"
    asked = failed(mac.quit, "TextEdit", authority=("window",))
    assert "unsaved changes" in asked.line() and "Untitled" in asked.line() and "--force" in asked.line()
    assert "quit" not in fake.scripts()
    refused = failed(mac.quit, "TextEdit", force=True, authority=("window",))     # --force alone is not a yes
    assert isinstance(refused, mac.Refused) and "quit" not in fake.scripts()
    mac.quit("TextEdit", force=True, authority=("window", "discard"))
    assert fake.of("osa", "quit")[0][2][2] == "discard"


def test_quit_reports_an_app_that_is_not_running_or_did_not_go(fake):
    assert "not running" in mac.quit("Spotify", authority=("window",))["say"]
    fake.osa["quit"] = ""                                # the app stays (its own save dialog is up)
    stuck = failed(mac.quit, "Notes", authority=("window",))
    assert "still open" in stuck.line() and stuck.line().startswith("FAILED: ")


def test_hide_takes_the_app_out_of_view_without_touching_the_front(fake):
    assert mac.hide("Notes")["say"] == "hid Notes"
    assert fake.of("osa", "hide")[0][2] == ["7"] and fake.front == 5


# ---- menu ---------------------------------------------------------------------------------------------------------

def test_menu_exact_path_is_one_background_call(fake):
    out = mac.menu("Preview", "File > Export…")
    assert out["delivery"] == "ax" and fake.of("driver", "invoke_menu")[0][2] == {"pid": 11, "path": ["File", "Export…"]}
    assert fake.scripts() == [] and "bring_to_front" not in fake.tools() and fake.front == 5


def test_menu_is_fuzzy_on_case_and_ellipsis(fake):
    paths = []

    def invoke(args):
        paths.append(args["path"])
        return {} if args["path"] == ["File", "Export as PDF…"] else Exception("invoke_menu: path segment not found")
    fake.driver["invoke_menu"] = invoke
    fake.osa["menu"] = lambda args: ({"names": ["Apple", "Preview", "File", "Edit"], "enabled": [True] * 4}
                                     if args[2:] == [] else
                                     {"names": ["Open…", None, "Export…", "Export as PDF…"], "enabled": [True, False, True, True]})
    out = mac.menu("preview", "file > export as pdf...")
    assert paths == [["file", "export as pdf..."], ["File", "Export as PDF…"]]
    assert out["say"] == "Preview: File > Export as PDF…" and fake.front == 5


def test_menu_falls_back_to_system_events_when_the_driver_cannot(fake):
    fake.driver["invoke_menu"] = Exception("invoke_menu: target accessibility window is unavailable")
    fake.osa["menu"] = lambda args: ({"ok": True} if args[1] == "press" else
                                     {"names": ["File"], "enabled": [True]} if len(args) == 2 else
                                     {"names": ["Export…"], "enabled": [True]})
    assert mac.menu("Preview", ["File", "Export…"])["delivery"] == "ax"
    assert fake.of("osa", "menu")[-1][2] == ["11", "press", "File", "Export…"]


def test_menu_says_what_is_there_when_a_segment_is_missing_or_greyed_out(fake):
    fake.driver["invoke_menu"] = Exception("path segment not found")
    fake.osa["menu"] = lambda args: ({"names": ["File", "Edit"], "enabled": [True, True]} if len(args) == 2 else
                                     {"names": ["Open…", "Export…"], "enabled": [True, False]})
    missing = failed(mac.menu, "Preview", "File > Print")
    assert 'no "Print" under File' in missing.line() and "Open…" in missing.line()
    assert "greyed out" in failed(mac.menu, "Preview", "File > Export").line()
    assert "press" not in [c[2][1] for c in fake.of("osa", "menu")]


def test_menu_item_that_sends_is_refused_even_when_the_user_would_approve(fake, approvals):
    approvals["answer"] = True
    refused = failed(mac.menu, "Mail", "Message > Send")
    assert isinstance(refused, mac.Refused) and "invoke_menu" not in fake.tools()
    assert "which sends, pays or deletes" in refused.line() and "pa_send_email" in refused.line()
    assert approvals["asked"] == [], "a send is never offered for approval here: the senders own that"


# ---- shortcut -----------------------------------------------------------------------------------------------------

DUMP = {"menus": [{"top": "File", "names": ["Open…", "Export…", "Close Window"], "chars": ["O", "E", "W"], "mods": [0, 1, 0],
                   "glyphs": [None, None, None], "enabled": [True, True, True]},
                  {"top": "Message", "names": ["Send"], "chars": ["D"], "mods": [1], "glyphs": [None], "enabled": [True]}]}


def test_shortcut_goes_to_the_menu_item_that_carries_it(fake):
    fake.osa["menu"] = DUMP
    out = mac.shortcut("Preview", "cmd+shift+e")
    assert out["delivery"] == "ax" and "File > Export…" in out["say"]
    assert fake.of("driver", "invoke_menu")[0][2]["path"] == ["File", "Export…"]
    assert "hotkey" not in fake.tools() and fake.front == 5


def test_shortcut_map_is_read_once_per_app_run_but_greyed_out_is_read_fresh(fake):
    modes = []

    def menus(args):
        modes.append(args[1])
        return DUMP if args[1] == "dump" else {"names": ["Open…", "Export…"], "enabled": [True, len(modes) < 3]}
    fake.osa["menu"] = menus
    mac.shortcut("Preview", "cmd+shift+e")
    mac.shortcut("Preview", "cmd+shift+e")
    assert modes == ["dump", "names"]                            # the slow read happened once
    assert "greyed out" in failed(mac.shortcut, "Preview", "cmd+shift+e").line()      # the third look finds it disabled
    fake.windows[2] = dict(PREVIEW, pid=99)                      # the app was restarted: its map is read again
    modes.clear()
    mac.shortcut("Preview", "cmd+o")
    assert modes == ["dump"]


def test_shortcut_without_a_menu_item_is_a_key_event_to_the_apps_process(fake):
    fake.osa["menu"] = DUMP
    out = mac.shortcut("Preview", "cmd+shift+k")
    assert out["delivery"] == "pid"
    assert fake.of("driver", "hotkey")[0][2] == {"pid": 11, "window_id": 110, "keys": ["cmd", "shift", "k"]}
    assert "bring_to_front" not in fake.tools()


def test_shortcut_takes_the_foreground_only_after_the_users_hands_are_still_and_puts_their_app_back(fake):
    fake.osa["menu"] = Exception("not allowed")              # no menu map: the key route
    fake.driver["hotkey"] = lambda args: {} if args.get("delivery_mode") == "foreground" else NOOP
    idle = iter([0.4, 1.0, 3.2])
    fake.idle = lambda: next(idle)
    out = mac.shortcut("Preview", "cmd+shift+k")
    assert out["delivery"] == "foreground" and fake.slept == [0.5, 0.5]
    hot = [c[2].get("delivery_mode") for c in fake.of("driver", "hotkey")]
    assert hot == [None, "foreground"]                           # background first
    assert fake.tools()[-1] == "bring_to_front" and fake.front == 5   # their app is in front again


def test_shortcut_gives_up_politely_when_the_user_never_pauses(fake):
    fake.osa["menu"] = DUMP
    fake.driver["hotkey"] = NOOP
    fake.idle = 0.2
    busy = failed(mac.shortcut, "Preview", "cmd+shift+k")
    assert "using the computer" in busy.line() and sum(fake.slept) == mac.IDLE_TIMEOUT
    assert [c[2].get("delivery_mode") for c in fake.of("driver", "hotkey")] == [None] and fake.front == 5


def test_shortcut_that_sends_or_closes_needs_approval(fake):
    fake.osa["menu"] = DUMP
    assert isinstance(failed(mac.shortcut, "Mail", "cmd+shift+d"), mac.Refused)       # Message > Send
    assert isinstance(failed(mac.shortcut, "Mail", "cmd+return"), mac.Refused)
    assert isinstance(failed(mac.shortcut, "Preview", "cmd+w"), mac.Refused)          # File > Close Window
    assert isinstance(failed(mac.shortcut, "Preview", "cmd+q"), mac.Refused)
    assert "invoke_menu" not in fake.tools() and "hotkey" not in fake.tools()
    assert mac.shortcut("Preview", "cmd+w", authority=("window",))["delivery"] == "ax"


# ---- read, find ---------------------------------------------------------------------------------------------------

def test_read_gives_the_windows_text_without_a_screenshot(fake):
    out = mac.read("Preview")
    assert "The quarterly report." in out["say"] and "Page 1 of 3" in out["say"] and out["say"].startswith('Preview — "report.pdf"')
    state = fake.of("driver", "get_window_state")[0][2]
    assert state["include_screenshot"] is False and state["window_id"] == 110
    assert len(mac.read("Preview", chars=30)["text"]) <= 30 and "more" in mac.read("Preview", chars=30)["say"]


def test_read_picks_the_window_by_number_and_fails_plainly(fake):
    fake.windows.append(win("Preview", 11, 111, "second.pdf", z=1))
    fake.elements[111] = [el("AXStaticText", "Second file")]
    assert "Second file" in mac.read("Preview", window=2)["say"]
    assert "has 2 windows" in failed(mac.read, "Preview", window=5).line()
    fake.elements[110] = [el("AXButton", "OK")]
    assert "no text" in failed(mac.read, "Preview").line()
    assert "not running" in failed(mac.read, "Keynote").line()


def test_find_lists_matches_with_role_and_number(fake):
    fake.elements[110].append(el("AXMenuItem", "Export as PDF…", token="t-pdf"))
    out = mac.find("Preview", "export")
    assert [(m["role"], m["label"], m["nth"]) for m in out["matches"]] == [("button", "Export", 1), ("menu item", "Export as PDF…", 2)]
    assert '1 button "Export"' in out["say"]
    assert "nothing" in failed(mac.find, "Preview", "zebra").line()


# ---- click --------------------------------------------------------------------------------------------------------

def test_click_presses_the_element_in_the_background(fake):
    out = mac.click("Preview", "Export")
    assert out["say"] == 'clicked "Export" (button) in Preview' and out["delivery"] == "ax"
    assert fake.of("driver", "click")[0][2] == {"pid": 11, "element_token": "t-export"}
    assert "bring_to_front" not in fake.tools() and fake.front == 5


def test_click_falls_to_the_process_then_to_the_foreground_after_the_idle_wait(fake):
    fake.driver["click"] = lambda args: NOOP if "element_token" in args else {}
    assert mac.click("Preview", "Export")["delivery"] == "pid"
    spot = fake.of("driver", "click")[-1][2]
    assert spot["window_id"] == 110 and spot["x"] == 100.0 and "delivery_mode" not in spot
    fake.calls.clear()
    fake.driver["click"] = lambda args: {} if args.get("delivery_mode") == "foreground" else NOOP
    idle = iter([1.0, 5.0])
    fake.idle = lambda: next(idle)
    assert mac.click("Preview", "Export")["delivery"] == "foreground"
    assert fake.slept == [0.5] and fake.front == 5 and fake.tools()[-1] == "bring_to_front"


def test_click_nth_ambiguity_and_a_miss(fake):
    fake.elements[110] += [el("AXButton", "Save", token="t-save2")]
    twice = failed(mac.click, "Preview", "Save")
    assert "2 elements" in twice.line() and "--nth" in twice.line() and "click" not in fake.tools()
    mac.click("Preview", "Save", nth=2)
    assert fake.of("driver", "click")[0][2]["element_token"] == "t-save2"
    miss = failed(mac.click, "Preview", "Zebra")
    assert miss.line().startswith('FAILED: nothing labelled "Zebra" in Preview') and "mac snapshot" in miss.line()


def test_click_on_a_send_button_is_refused_even_when_the_label_was_typed_loosely(fake, approvals):
    approvals["answer"] = True
    refused = failed(mac.click, "Mail", "send")
    assert isinstance(refused, mac.Refused) and "click" not in fake.tools()
    assert 'press "Send"' in refused.line() and "which sends, pays or deletes" in refused.line()
    assert isinstance(failed(mac.click, "Mail", "button:Sen"), mac.Refused)   # judged by the real label, not the typed one
    assert approvals["asked"] == []


def test_one_approval_covers_one_command_only(fake, approvals):
    approvals["answer"] = True
    assert mac.allowed("window", what="close a window") is True
    assert mac.allowed("window", what="close another window") is True       # the same command: asked once
    assert len(approvals["asked"]) == 1
    mac.main(["help"])                                                     # help returns before a command starts
    mac.main(["nonsense-verb"])                                            # a new command: approvals start over
    approvals["answer"] = False
    assert mac.allowed("window", what="close a window") is False
    assert len(approvals["asked"]) == 2


def test_a_send_label_is_read_through_bidi_marks_and_shortcut_hints():
    assert mac.is_send_label("Send \u202a(⌘Enter)\u202c") and mac.is_send_label("Send \\u202a(⌘Enter)\\u202c")
    assert mac.is_send_label("  Post   now ") and not mac.is_send_label("Comment from Alex 1 hour ago")


def test_click_on_a_window_control_needs_approval(fake, approvals):
    fake.elements[110] += [el("AXButton", "close button", token="t-x", subrole="AXCloseButton"),
                           el("AXButton", "", token="t-unnamed")]
    refused = failed(mac.click, "Preview", "close button")
    assert isinstance(refused, mac.Refused) and "click" not in fake.tools()
    approvals["answer"] = True
    assert mac.click("Preview", "close button")["delivery"] == "ax"
    assert approvals["asked"][-1][0] == "mac.window"


def test_click_refuses_password_fields_and_password_apps(fake):
    fake.elements[110] += [el("AXTextField", "Password", token="t-pw", subrole="AXSecureTextField")]
    assert "secure" in failed(mac.click, "Preview", "Password").line()
    fake.windows.append(win("Keychain Access", 20, 200, "Keychain Access"))
    for call in (mac.read, mac.snapshot):
        assert isinstance(failed(call, "Keychain Access"), mac.Refused)
    assert "get_window_state" not in [c[1] for c in fake.of("driver") if c[2].get("window_id") == 200]


# ---- type ---------------------------------------------------------------------------------------------------------

def test_type_into_a_named_field_sets_its_value_and_checks_it(fake):
    out = mac.type_text("Preview", "report", into="File name")
    assert out["say"] == 'typed 6 chars into "File name" in Preview' and out["delivery"] == "ax"
    assert fake.of("driver", "set_value")[0][2] == {"pid": 11, "window_id": 110, "element_token": "t-name", "value": "report"}
    assert "type_text" not in fake.tools() and fake.front == 5


def test_type_without_a_field_uses_the_one_empty_field_then_keys_then_the_foreground(fake):
    assert mac.type_text("WhatsApp", "hello")["delivery"] == "ax"
    fake.elements[130][0]["value"] = "draft"                     # setting a value would replace that text: keys instead
    assert mac.type_text("WhatsApp", "hello")["delivery"] == "pid"
    assert fake.of("driver", "type_text")[-1][2] == {"pid": 13, "window_id": 130, "text": "hello"}
    fake.driver["type_text"] = lambda args: {} if args.get("delivery_mode") == "foreground" else NOOP
    assert mac.type_text("WhatsApp", "hello")["delivery"] == "foreground" and fake.front == 5


def test_type_never_goes_into_a_secure_field(fake):
    fake.elements[110] += [el("AXSecureTextField", "Passcode", value="", token="t-pw")]
    refused = failed(mac.type_text, "Preview", "hunter2", into="Passcode")
    assert isinstance(refused, mac.Refused) and "set_value" not in fake.tools() and "type_text" not in fake.tools()
    fake.osa["focus"] = "AXSecureTextField"                      # the field the keys would land in
    assert isinstance(failed(mac.type_text, "Preview", "hunter2"), mac.Refused)
    assert "set_value" not in fake.tools() and "type_text" not in fake.tools()


def test_type_reports_a_field_that_did_not_take_the_text(fake):
    fake.driver["set_value"] = {}                                # says done, but the value does not change
    fake.driver["type_text"] = Exception("type_text failed: no focus")
    fake.driver["click"] = Exception("click failed")
    wrong = failed(mac.type_text, "Preview", "report", into="File name")
    assert "did not take" in wrong.line()


def test_submit_presses_return_and_is_a_send_in_a_chat_app(fake, approvals):
    out = mac.type_text("Preview", "report", into="File name", submit=True)
    assert "and pressed Return" in out["say"]
    assert fake.of("driver", "press_key")[0][2] == {"pid": 11, "window_id": 110, "key": "return"}
    refused = failed(mac.type_text, "WhatsApp", "on my way", submit=True)
    assert isinstance(refused, mac.Refused) and "set_value" not in [c[1] for c in fake.of("driver") if c[2].get("pid") == 13]
    assert isinstance(failed(mac.type_text, "WhatsApp", "line one\n"), mac.Refused)
    approvals["answer"] = True
    assert isinstance(failed(mac.type_text, "WhatsApp", "on my way", submit=True), mac.Refused)
    assert approvals["asked"] == [], "a chat send is never offered for approval here"


# ---- window -------------------------------------------------------------------------------------------------------

def test_window_moves_resizes_and_minimises_in_the_background(fake):
    assert mac.window("Notes", "move", "40", "60")["say"] == "moved Notes to 40,60"
    assert fake.of("osa", "window")[-1][2] == ["7", "1", "move", "40", "60"]
    mac.window("Notes", "resize", 800, 600)
    assert fake.of("osa", "window")[-1][2] == ["7", "1", "resize", "800", "600"]
    mac.window("Notes", "minimize")
    assert fake.of("osa", "window")[-1][2][:3] == ["7", "1", "minimize"]
    assert fake.front == 5 and "bring_to_front" not in fake.tools()
    assert "move needs" in failed(mac.window, "Notes", "move", "x").line()


def test_window_front_brings_it_forward_and_stays(fake):
    assert mac.window("Notes", "front")["say"] == "Notes is in front"
    assert fake.of("driver", "bring_to_front")[0][2] == {"pid": 7, "window_id": 70} and fake.front == 7


def test_window_close_needs_approval_and_asks_about_unsaved_changes(fake):
    assert isinstance(failed(mac.window, "TextEdit", "close"), mac.Refused)
    fake.osa["unsaved"] = "Untitled\n"
    asked = failed(mac.window, "TextEdit", "close", authority=("window",))
    assert "unsaved changes" in asked.line() and not [c for c in fake.of("osa", "window")]
    mac.window("TextEdit", "close", force=True, authority=("window", "discard"))
    assert fake.of("osa", "window")[-1][2][:3] == ["14", "1", "close"]


# ---- notes, finder, clipboard -------------------------------------------------------------------------------------

def test_notes_add_and_search(fake):
    assert mac.notes_add("Call the bank\nabout the card")["say"] == 'noted "Call the bank"'
    body = fake.of("osa", "note")[0][2][0]
    assert body == "<div>Call the bank</div><div>about the card</div>"
    assert "empty" in failed(mac.notes_add, "  ").line()
    fake.osa["notes"] = [{"name": "Bank", "text": "Call the bank about the card", "date": "2030-01-12"}]
    out = mac.notes_search("bank")
    assert out["notes"][0]["name"] == "Bank" and "Bank (2030-01-12): Call the bank" in out["say"]
    fake.osa["notes"] = []
    assert mac.notes_search("zebra")["say"] == 'no note mentions "zebra"'


def test_finder_reveal_and_open(fake, tmp_path):
    path = tmp_path / "a b.txt"
    path.write_text("x")
    assert mac.finder("reveal", str(path))["say"] == f"revealed {path}"
    assert fake.of("sh")[-1][1] == ["open", "-R", str(path)]
    mac.finder("open", str(path))
    assert fake.of("sh")[-1][1] == ["open", str(path)]
    assert "no such file" in failed(mac.finder, "reveal", str(tmp_path / "nope")).line()


def test_clipboard_get_and_set(fake):
    fake.sh["pbpaste"] = (0, "copied words", "")
    assert mac.clipboard_get()["say"] == "copied words"
    assert mac.clipboard_set("new text")["say"] == "copied 8 chars"
    assert fake.of("sh")[-1][1:] == (["pbcopy"], "new text")


# ---- what is in front, screen -------------------------------------------------------------------------------------

def test_say_what_is_front(fake):
    fake.osa["front"] = "Safari\nExample Corp\nchurn by cohort"
    out = mac.say_what_is_front()
    assert out == {"app": "Safari", "title": "Example Corp", "selected": "churn by cohort",
                   "say": 'front: Safari — "Example Corp" — selected: "churn by cohort"'}
    assert fake.tools() == []


def test_screen_is_the_front_app_all_windows_and_its_text(fake):
    fake.front = 11
    out = mac.screen()
    assert out["say"].startswith('front: Preview — "report.pdf"') and "Notes: \"Shopping\"" in out["say"]
    assert "The quarterly report." in out["say"] and out["need_screenshot"] is False


def test_screen_says_need_screenshot_only_when_accessibility_gives_nothing(fake):
    fake.front = 11
    fake.elements[110] = []
    out = mac.screen()
    assert out["need_screenshot"] is True and "NEED SCREENSHOT" in out["say"] and "front: Preview" in out["say"]


# ---- plan then batch ----------------------------------------------------------------------------------------------

def test_snapshot_is_one_compact_read_with_stable_numbers_and_the_menus(fake):
    fake.osa["menu"] = DUMP
    out = mac.snapshot("Preview")
    say = out["say"]
    assert say.startswith('Preview — "report.pdf"') and len(say) <= 2500
    assert 'buttons: 1 "Export" · 2 "Share" · 6 "Save"' in say
    assert 'fields: 3 "File name"=""' in say and "menus: File > Open…, Export…, Close Window" in say
    assert "frame" not in say and "t-export" not in say
    fake.elements[110] = [el("AXButton", f"Button number {i}", token=f"t{i}") for i in range(400)]
    assert len(mac.snapshot("Preview")["say"]) <= 2500


def test_do_runs_the_whole_batch_with_one_look_per_step_and_checks_each(fake):
    out = mac.do("Preview", [["click", "Export"], ["type", "File name", "report"], ["click", "Save"]])
    assert out["done"] == 3 and out["say"].startswith("done 3/3: ")
    acts = [(c[1], c[2].get("element_token")) for c in fake.of("driver") if c[1] in ("click", "set_value")]
    assert acts == [("click", "t-export"), ("set_value", "t-name"), ("click", "t-save")]
    assert fake.front == 5


def test_do_stops_at_the_first_failed_step_and_says_which(fake):
    stopped = failed(mac.do, "Preview", [["click", "Export"], ["click", "Zebra"], ["click", "Save"]])
    line = stopped.line()
    assert line.startswith("FAILED: step 2 of 3 (click \"Zebra\")") and 'done before it: clicked "Export"' in line
    assert [c[2].get("element_token") for c in fake.of("driver", "click")] == ["t-export"]


def test_do_waits_for_an_element_the_step_before_brings_up(fake):
    late = el("AXButton", "Replace", token="t-replace")
    looks = []

    def state(args):
        looks.append(1)
        if len(looks) == 4:
            fake.elements[110].append(late)
        return None
    fake.driver["get_window_state"] = state
    out = mac.do("Preview", [["click", "Save"], ["click", "Replace"]])
    assert out["done"] == 2 and fake.slept


def test_do_checks_what_a_step_expects(fake):
    stopped = failed(mac.do, "Preview", [["click", "Export", {"expect": "Format"}], ["click", "Save"]])
    assert "step 1 of 2" in stopped.line() and '"Format" did not appear' in stopped.line()
    assert [c[2].get("element_token") for c in fake.of("driver", "click")] == ["t-export"]
    out = mac.do("Preview", [["click", "Export", {"expect": "Save"}], ["menu", "File > Export…"], ["key", "cmd+shift+k"]])
    assert out["done"] == 3


def test_do_refuses_a_batch_with_a_send_in_it_before_doing_anything(fake, approvals):
    approvals["answer"] = True
    refused = failed(mac.do, "Mail", [["type", "Subject", "Hi"], ["click", "Send"]])
    assert isinstance(refused, mac.Refused) and "step 2" in refused.line()
    assert "set_value" not in fake.tools() and "click" not in fake.tools()
    assert approvals["asked"] == []
    assert "not a list of steps" in failed(mac.do, "Mail", "nonsense").line()
    assert "step 1" in failed(mac.do, "Mail", [["dance", "x"]]).line()


# ---- the command line ---------------------------------------------------------------------------------------------

def test_cli_prints_one_line_and_exits_zero(fake, capsys):
    assert mac.main(["click", "Preview", "Export"]) == 0
    assert capsys.readouterr().out.strip() == 'clicked "Export" (button) in Preview'
    assert mac.main(["type", "Preview", "report", "--into", "File name", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["delivery"] == "ax"
    assert mac.main(["do", "Preview", '[["click","Export"],["click","Save"]]']) == 0
    assert capsys.readouterr().out.startswith("done 2/2")
    assert mac.main(["read", "Preview", "--chars", "20", "--window", "1"]) == 0
    assert mac.main(["clipboard", "set", "a", "b"]) == 0 and fake.of("sh")[-1][2] == "a b"


def test_cli_failure_is_one_failed_line_and_a_non_zero_exit(fake, capsys):
    assert mac.main(["click", "Preview", "Zebra"]) == 1
    out = capsys.readouterr().out.strip()
    assert out.startswith("FAILED: ") and "\n" not in out and "Next:" in out
    assert mac.main(["click", "Mail", "Send"]) == 3
    assert capsys.readouterr().out.startswith("FAILED: refused: ")
    assert mac.main(["frobnicate"]) == 2 and mac.main([]) == 0
    assert mac.main(["click", "Preview"]) == 2
    fake.driver["list_windows"] = Exception("boom")
    assert mac.main(["apps"]) == 1 and capsys.readouterr().out.count("FAILED: ") >= 1


def test_cli_read_only_names(fake, capsys):
    fake.sh["pbpaste"] = (0, "words", "")
    assert mac.main(["clipboard-get"]) == 0 and "words" in capsys.readouterr().out
    fake.osa["notes"] = []
    assert mac.main(["notes-search", "bank"]) == 0
    assert mac.main(["reminders", "add", "x"]) == 1 and "reminders" in capsys.readouterr().out
    assert {"apps", "read", "find", "screen", "snapshot", "say-what-is-front", "clipboard-get",
            "notes-search"} <= set(mac.READ_VERBS)
