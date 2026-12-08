"""The user's terminals: list, read, watch, type, key, open, and the approval before any typing.

Every osascript, ps and lsof answer here is a fake shaped like what macOS prints. Nothing here types into a real
terminal, and the approval gate is a fake transport (the conftest's default: no core, so nobody approves).
"""
import json
import sys

import pytest

from personal_agent import gate, terminals

FS, RS = terminals.FS, terminals.RS

# `ps -axww -o pid=,pgid=,tpgid=,stat=,tty=,args=` (trimmed to four tabs).
PS = """\
  664     1     1 S    ??       /System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal
  722   722  1649 Ss   ttys000  login -pfl alex /bin/bash -c exec -la zsh /bin/zsh
  727   727  1649 S    ttys000  -zsh
 1649  1649  1649 S+   ttys000  codex --full-auto
 1729  1649  1649 S+   ttys000  npm exec some-mcp-server@1.0.0
  731   731   739 Ss   ttys001  login -pfl alex /bin/bash -c exec -la zsh /bin/zsh
  739   739   739 S+   ttys001  -zsh
  738   738  3054 Ss   ttys002  login -pfl alex /bin/bash -c exec -la zsh /bin/zsh
  753   753  3054 S    ttys002  -zsh
 3054  3054  3054 S+   ttys002  codex --full-auto
36831  3054  3054 S+   ttys002  caffeinate -i -t 300
  759   759  4100 Ss   ttys003  login -pfl alex /bin/bash -c exec -la zsh /bin/zsh
  786   786  4100 S    ttys003  -zsh
 4100  4100  4100 S+   ttys003  npm test
"""
COMM = ("/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal\n/usr/sbin/cfprefsd\n")
# `lsof -a -d cwd -Fpn -p ...`
LSOF = ("p727\nfcwd\nn/home/alex/projects/acme-web\np1649\nfcwd\nn/home/alex/projects/acme-web\n"
        "p739\nfcwd\nn/home/alex/projects/notes app\np3054\nfcwd\nn/home/alex/projects/widget\n"
        "p4100\nfcwd\nn/home/alex/projects/shop api\n")

# What `contents of tab` held: a coding agent at rest, working, and asking; a shell prompt; a test run.
AGENT_REST = """\
⏺ Background command "Merge the search branch" completed (exit code 0)

⏺ Merged and pushed. One thing is left: I still need your OK to restart the staging database.

────────────────────────────────────────────────────────────────────────────────────────────────────
❯
────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on · 3 shells
  ⏺ main



"""
AGENT_WORKING = """\
⏺ Running the parser tests now.

✳ Thinking… (1s · ↓ 7 tokens)
────────────────────────────────────────────────────────────────────────────────────────────────────
❯ deploy it to staging when done
────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on · 3 shells
  ⏺ main
"""
AGENT_ASKS = """\
⏺ Bash(rm -rf build && npm run build)

 Bash command

   rm -rf build && npm run build

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for rm commands in this project
   3. No, and tell the agent what to do differently (esc)

Enter to select · ↑/↓ to navigate · Esc to cancel
"""
SHELL = "Last login: Mon Jan  5 09:00:00 on ttys002\nalex@laptop notes app % \n\n\n"
TESTS = "> shop-api@1.0.0 test\n> jest\n\n PASS  src/a.test.ts\n RUNS  src/b.test.ts\n"


def record(wid, idx, tab, tty, busy, title, selected, wname, front, body):
    return FS.join(["Terminal", str(wid), str(idx), str(tab), f"/dev/{tty}", "true" if busy else "false", title,
                    "true" if selected else "false", wname, "true" if front else "false", body]) + RS


SCREENS = {"ttys000": AGENT_REST, "ttys001": SHELL, "ttys002": AGENT_WORKING, "ttys003": TESTS}
TITLES = {
    "ttys000": (24, "✳ acme web search", "acme-web — ✳ acme web search — codex --full-auto — 100×56"),
    "ttys001": (27, "Terminal", "notes app — -zsh — 100×56"),
    "ttys002": (25, "◑ widget refactor", "widget — ◑ widget refactor — caffeinate ◂ codex --full-auto — 100×56"),
    "ttys003": (26, "Terminal", "shop api — npm test — 100×56"),
}


class Fake:
    """osascript, ps, lsof and ioreg, answering like macOS does."""

    def __init__(self):
        self.screens = dict(SCREENS)
        self.calls = []          # (script name, args) for every osascript
        self.idle = [30.0]
        self.apps = COMM
        self.open_tty = "/dev/ttys009"
        self.keys_answer = "ok"
        self.screen_feed = {}    # tty -> list of screens returned one per read

    def listing(self):
        out = ""
        for i, (tty, (wid, title, wname)) in enumerate(TITLES.items(), start=1):
            out += record(wid, i, 1, tty, tty != "ttys001", title, True, wname, i == 1, self.screens.get(tty, ""))
        return out

    def __call__(self, argv, stdin=None, timeout=20):
        if argv[:2] == ["ps", "-axo"]:
            return 0, self.apps, ""
        if argv[:2] == ["ps", "-axww"]:
            return 0, PS, ""
        if argv[0] == "lsof":
            return 0, LSOF, ""
        if argv[0] == "ioreg":
            idle = self.idle.pop(0) if len(self.idle) > 1 else self.idle[0]
            return 0, f'  |   "HIDIdleTime" = {int(idle * 1e9)}\n', ""
        assert argv[:2] == ["osascript", "-"], argv
        name = next(k for k in dir(terminals) if k.isupper() and getattr(terminals, k) == stdin)
        args = argv[2:]
        self.calls.append((name, args))
        if name == "TERMINAL_LIST":
            return 0, self.listing() + "\n", ""
        if name in ("TERMINAL_READ", "ITERM_READ"):
            feed = self.screen_feed.get(args[0])
            if feed:
                body = feed.pop(0) if len(feed) > 1 else feed[0]
                if body is None:
                    return 1, "", "execution error: no tab on /dev/" + args[0]
                return 0, body + "\n", ""
            if len(args) > 1 and args[1] == "history":
                return 0, "older line 1\nolder line 2\n" + self.screens.get(args[0], "") + "\n", ""
            return 0, self.screens.get(args[0], "") + "\n", ""
        if name in ("TERMINAL_SCRIPT", "ITERM_WRITE"):
            return 0, ("ok" if args[0] in self.screens else "missing") + "\n", ""
        if name == "TERMINAL_KEYS":
            return 0, self.keys_answer + "\n", ""
        if name in ("TERMINAL_OPEN", "ITERM_OPEN"):
            return 0, self.open_tty + "\n", ""
        raise AssertionError(name)

    def typed(self):
        return [(n, a) for n, a in self.calls if n in ("TERMINAL_SCRIPT", "ITERM_WRITE", "TERMINAL_KEYS")]


@pytest.fixture
def fake(monkeypatch):
    runner = Fake()
    monkeypatch.setattr(terminals, "RUN", runner)
    monkeypatch.setattr(terminals, "tty_mode", lambda name: "raw")
    terminals.LIST_ERRORS.clear()
    return runner


@pytest.fixture
def core(monkeypatch):
    """A core that answers every question with `answer["approved"]` and keeps the questions."""
    asked, answer = [], {"approved": True}

    def transport(frame, connect_timeout, wait_timeout):
        asked.append(frame)
        return {"type": gate.ANSWER, "id": frame["id"], "approved": answer["approved"]}
    monkeypatch.setattr(gate, "_transport", transport)
    return asked, answer


# ---- ids and parsing --------------------------------------------------------------------------------------------
def test_a_tab_is_named_by_its_tty_in_any_spelling():
    assert terminals.norm_id("/dev/ttys004") == terminals.norm_id("ttys004") == terminals.norm_id("s004") == "ttys004"
    assert terminals.norm_id("TTYS012") == "ttys012"
    for bad in ("", "4", "tab 1", "ttys", "/dev/console", "ttys004; rm"):
        assert terminals.norm_id(bad) == ""


def test_the_listing_records_parse_with_titles_that_hold_commas_and_dashes():
    text = (record(24, 1, 1, "ttys000", True, "✳ acme, round 2", True, "acme-web — ✳ x — 100×56", True, AGENT_REST)
            + record(27, 4, 2, "ttys001", False, "", False, "notes app — -zsh — 100×56", False, SHELL) + "\n")
    rows = terminals.parse_listing(text)
    assert [r["id"] for r in rows] == ["ttys000", "ttys001"]
    assert rows[0]["title"] == "✳ acme, round 2" and rows[0]["window"] == 24 and rows[0]["front"] is True
    assert rows[1]["tab"] == 2 and rows[1]["selected"] is False and rows[1]["text"] == SHELL


def test_a_record_without_a_tty_or_cut_short_is_skipped():
    text = FS.join(["Terminal", "9", "1", "1", "", "false", "", "false", "", "false", ""]) + RS + "Terminal" + FS + RS
    assert terminals.parse_listing(text) == []


def test_the_scripts_skip_a_closed_window_terminal_keeps_for_reopen():
    # A closed window stays in `windows` with `tabs` = missing value; without the guard the whole list fails.
    for name in ("TERMINAL_LIST", "TERMINAL_READ", "TERMINAL_SCRIPT", "TERMINAL_KEYS"):
        assert "if ts is missing value then set ts to {}" in getattr(terminals, name), name


def test_scripts_read_contents_by_specifier_not_through_the_loop_variable():
    # `contents of t` is AppleScript's own dereference: it returns the tab object, not its text.
    for name in ("TERMINAL_LIST", "TERMINAL_READ"):
        assert "contents of t\n" not in getattr(terminals, name) and "contents of tab ti of window id wid" in getattr(
            terminals, name)
    assert " kind " not in terminals.TERMINAL_SCRIPT, "`kind` is a reserved word in AppleScript"


def test_the_foreground_job_is_the_terminals_process_group_leader(fake):
    table = terminals.processes()
    assert terminals.foreground(table["ttys000"])["name"] == "codex"
    assert terminals.foreground(table["ttys001"])["name"] == "zsh"
    assert terminals.foreground(table["ttys003"])["name"] == "npm"
    assert terminals.program_name("/opt/homebrew/Cellar/node/26.0.0/bin/node /x/cli.js") == "node"
    assert terminals.program_name("-zsh") == "zsh"
    assert "??" not in table


def test_the_working_folders_come_from_one_lsof(fake):
    assert terminals.cwds([1649, 739])[739] == "/home/alex/projects/notes app"
    assert terminals.cwds([]) == {}


def test_the_last_line_skips_an_agents_input_box_and_status():
    assert terminals.summary(terminals.clean_lines(AGENT_REST)).startswith("⏺ Merged and pushed")
    assert terminals.summary(terminals.clean_lines(AGENT_WORKING)) == "✳ Thinking… (1s · ↓ 7 tokens)"
    assert terminals.summary(terminals.clean_lines(SHELL)) == "alex@laptop notes app %"
    assert terminals.summary([]) == ""


def test_a_question_on_screen_is_seen():
    assert terminals.asks(terminals.clean_lines(AGENT_ASKS)) == "Do you want to proceed?"
    assert terminals.asks(["Overwrite package.json? [y/N]"]) == "Overwrite package.json? [y/N]"
    assert terminals.asks(terminals.clean_lines(AGENT_REST)) == ""


# ---- list and read ----------------------------------------------------------------------------------------------
def test_list_shows_every_tab_with_what_runs_there(fake):
    tabs = {t["id"]: t for t in terminals.list_tabs()}
    assert set(tabs) == {"ttys000", "ttys001", "ttys002", "ttys003"}
    web = tabs["ttys000"]
    assert (web["program"], web["state"], web["cwd"]) == ("codex", "idle", "/home/alex/projects/acme-web")
    assert web["last"].startswith("⏺ Merged and pushed")
    assert tabs["ttys002"]["state"] == "busy", "a spinner in the title / caffeinate on its tty: the agent is working"
    assert tabs["ttys001"]["state"] == "idle" and tabs["ttys001"]["program"] == "zsh"
    assert tabs["ttys003"]["state"] == "busy" and tabs["ttys003"]["program"] == "npm"
    assert [n for n, _a in fake.calls] == ["TERMINAL_LIST"], "one osascript for the whole list, nothing typed"


def test_list_asks_no_app_that_is_not_open(fake):
    fake.apps = "/usr/sbin/cfprefsd\n"
    assert terminals.list_tabs() == [] and fake.calls == []


def test_a_list_that_fails_says_why_instead_of_no_tabs(fake, monkeypatch):
    def broken(script, *args, timeout=20):
        raise terminals.TermError("Not authorized to send Apple events")
    monkeypatch.setattr(terminals, "osa", broken)
    out = terminals.run_action({"action": "list"})
    assert out["count"] == 0 and "Apple events" in out["errors"]["Terminal"]


def test_a_waiting_agent_session_shows_its_question(fake):
    fake.screens["ttys000"] = AGENT_ASKS
    tab = terminals.find("ttys000")
    assert tab["state"] == "waiting" and tab["asks"] == "Do you want to proceed?"


def test_read_gives_the_last_lines_and_reaches_into_the_scrollback(fake):
    out = terminals.read("ttys003", lines=2)
    assert out["text"] == " PASS  src/a.test.ts\n RUNS  src/b.test.ts"
    out = terminals.read("/dev/ttys003", lines=50)
    assert out["text"].startswith("older line 1") and ("TERMINAL_READ", ["ttys003", "history"]) in fake.calls


def test_read_of_an_unknown_id_says_so(fake):
    with pytest.raises(terminals.TermError, match="no Terminal or iTerm2 tab on ttys044"):
        terminals.read("ttys044")
    with pytest.raises(terminals.TermError, match="not a terminal id"):
        terminals.read("the acme one")


# ---- typing and keys (the drivers themselves; the tool and the helper ask first) --------------------------------
def test_a_line_into_a_shell_is_one_do_script_burst(fake):
    sleeps = []
    out = terminals.type_text("ttys001", "npm test", sleep=sleeps.append)
    assert fake.typed() == [("TERMINAL_SCRIPT", ["ttys001", "text", "npm test"])]
    assert out["via"] == "script" and sleeps == []


def test_a_line_into_an_agent_tui_is_the_burst_then_a_lone_return(fake):
    sleeps = []
    out = terminals.type_text("ttys000", "run the tests and commit", sleep=sleeps.append)
    assert fake.typed() == [("TERMINAL_SCRIPT", ["ttys000", "text", "run the tests and commit"]),
                            ("TERMINAL_SCRIPT", ["ttys000", "text", ""])]
    assert sleeps == [terminals.SUBMIT_PAUSE_S] and out["via"] == "script+enter"


def test_a_line_is_refused_while_the_agent_shows_a_menu(fake):
    fake.screens["ttys000"] = AGENT_ASKS
    with pytest.raises(terminals.TermError, match="pick the highlighted option"):
        terminals.type_text("ttys000", "yes go ahead", sleep=lambda s: None)
    assert fake.typed() == []


def test_nothing_is_typed_into_an_editor(fake, monkeypatch):
    real = terminals.processes
    monkeypatch.setattr(terminals, "processes", lambda: {**real(), "ttys001": [
        {"pid": 739, "pgid": 900, "tpgid": 900, "stat": "S", "args": "-zsh", "name": "zsh"},
        {"pid": 900, "pgid": 900, "tpgid": 900, "stat": "S+", "args": "vim src/app.ts", "name": "vim"}]})
    with pytest.raises(terminals.TermError, match="editor"):
        terminals.type_text("ttys001", ":wq", sleep=lambda s: None)


def test_enter_is_a_lone_return_and_never_takes_the_screen(fake):
    terminals.key("ttys000", "enter", sleep=lambda s: None)
    assert fake.typed() == [("TERMINAL_SCRIPT", ["ttys000", "text", ""])]


def test_ctrl_c_and_y_into_a_shell_or_a_line_program_go_without_focus(fake, monkeypatch):
    monkeypatch.setattr(terminals, "tty_mode", lambda name: "line")
    terminals.key("ttys003", "ctrl-c")
    terminals.key("ttys003", "Y")
    terminals.key("ttys001", "control-c")
    assert fake.typed() == [("TERMINAL_SCRIPT", ["ttys003", "byte", "3"]), ("TERMINAL_SCRIPT", ["ttys003", "text", "y"]),
                            ("TERMINAL_SCRIPT", ["ttys001", "byte", "3"])]


def test_a_key_into_an_agent_tui_is_pressed_alone_with_the_screen_borrowed(fake):
    from personal_agent import agent_hooks
    fake.idle = [0.2, 0.4, 2.0]         # the user is typing: it waits for a pause first
    sleeps = []
    out = terminals.key("ttys000", "esc", sleep=sleeps.append)
    assert fake.typed() == [("TERMINAL_KEYS", ["ttys000", "esc", "esc"])]
    assert out["via"] == "keys" and sleeps == [0.25, 0.25]
    assert agent_hooks.hands_at() > 0, "the key press is stamped as the agent's own input"


def test_the_screen_is_not_borrowed_while_the_user_keeps_typing(fake):
    fake.idle = [0.1]
    with pytest.raises(terminals.TermError, match="the user is typing"):
        terminals.key("ttys000", "esc", sleep=lambda s: None)
    assert fake.typed() == []


def test_a_key_that_found_another_front_tab_reports_it(fake):
    fake.keys_answer = "abort: the front tab was com.apple.Terminal /dev/ttys001, not /dev/ttys000"
    with pytest.raises(terminals.TermError, match="abort"):
        terminals.key("ttys000", "1", sleep=lambda s: None)


def test_via_script_keeps_keys_off_the_screen(fake):
    terminals.key("ttys000", "esc", via="script")
    assert fake.typed() == [("TERMINAL_SCRIPT", ["ttys000", "byte", "27"])]


def test_iterm_sessions_get_exact_bytes_and_never_focus(fake):
    tabs = terminals.list_tabs()
    for tab in tabs:
        tab["app"] = "iTerm2"
    sleeps = []
    terminals.key("ttys000", "esc", tabs=tabs, sleep=sleeps.append)
    terminals.key("ttys000", "y", tabs=tabs)
    terminals.type_text("ttys000", "hello", tabs=tabs, sleep=sleeps.append)
    assert fake.typed() == [("ITERM_WRITE", ["ttys000", "byte", "27"]), ("ITERM_WRITE", ["ttys000", "byte", "121"]),
                            ("ITERM_WRITE", ["ttys000", "text", "hello"]), ("ITERM_WRITE", ["ttys000", "byte", "13"])]


def test_an_unknown_key_is_refused(fake):
    with pytest.raises(terminals.TermError, match="key must be one of"):
        terminals.key("ttys000", "cmd-q")


def test_a_closed_tab_is_reported_not_typed_elsewhere(fake):
    tabs = terminals.list_tabs()
    del fake.screens["ttys001"]
    with pytest.raises(terminals.TermError, match="gone"):
        terminals.type_text("ttys001", "ls", tabs=tabs)


# ---- the approval gate ------------------------------------------------------------------------------------------
def test_the_tool_lists_and_reads_without_asking(fake, core):
    asked, _answer = core
    out = json.loads(terminals.pa_terminals({"action": "list"}))
    assert out["success"] and out["count"] == 4
    out = json.loads(terminals.pa_terminals({"action": "read", "id": "ttys003", "lines": 2}))
    assert out["success"] and "RUNS" in out["text"]
    assert asked == []


def test_nothing_is_typed_when_no_core_answers(fake):
    out = json.loads(terminals.pa_terminals({"action": "type", "id": "ttys001", "text": "ls"}, session_id="s1"))
    assert out["success"] is False and "approval" in out["error"]
    assert fake.typed() == []


def test_nothing_is_typed_when_the_user_denies(fake, core):
    asked, answer = core
    answer["approved"] = False
    out = json.loads(terminals.pa_terminals({"action": "type", "id": "ttys001", "text": "rm -rf build"}))
    assert out["success"] is False and fake.typed() == [] and len(asked) == 1


def test_the_card_shows_the_exact_line_and_the_tab_and_typing_follows_a_yes(fake, core):
    asked, _answer = core
    out = json.loads(terminals.pa_terminals({"action": "type", "id": "ttys001", "text": "npm test"},
                                            session_id="s1", tool_call_id="call-7"))
    assert out["success"] and fake.typed() == [("TERMINAL_SCRIPT", ["ttys001", "text", "npm test"])]
    frame = asked[0]
    assert frame["kind"] == terminals.GATE_KIND and frame["tool"] == "pa_terminals"
    assert frame["session_id"] == "s1" and frame["tool_call_id"] == "call-7"
    assert "npm test" in frame["detail"] and "ttys001" in frame["detail"] and "zsh" in frame["detail"]


def test_a_line_that_would_be_refused_anyway_never_asks(fake, core):
    asked, _answer = core
    fake.screens["ttys000"] = AGENT_ASKS
    out = json.loads(terminals.pa_terminals({"action": "type", "id": "ttys000", "text": "yes"}))
    assert out["success"] is False and "highlighted option" in out["error"] and asked == []


def test_a_key_and_an_open_ask_too(fake, core, tmp_path, monkeypatch):
    asked, _answer = core
    monkeypatch.setattr(terminals, "OPEN_SETTLE_S", 0)
    assert json.loads(terminals.pa_terminals({"action": "key", "id": "ttys003", "key": "ctrl-c"}))["success"]
    assert "ctrl-c" in asked[0]["summary"]
    fake.screens["ttys009"] = "alex@laptop % npm run dev\n"
    out = json.loads(terminals.pa_terminals({"action": "open", "command": "npm run dev", "cwd": str(tmp_path)}))
    assert out["success"] and out["id"] == "ttys009"
    assert "npm run dev" in asked[1]["detail"]


def test_the_helper_refuses_without_approval_and_lists_freely(fake, capsys):
    assert terminals.main(["type", "ttys001", "ls"]) == 3
    assert "refused" in capsys.readouterr().err and fake.typed() == []
    assert terminals.main(["list"]) == 0
    assert "ttys003" in capsys.readouterr().out


# ---- open and watch ---------------------------------------------------------------------------------------------
def test_open_runs_the_command_in_its_folder_and_returns_the_new_tty(fake, tmp_path):
    folder = tmp_path / "my app"
    folder.mkdir()
    out = terminals.open_tab("npm test", cwd=str(folder), sleep=lambda s: None)
    assert out["id"] == "ttys009"
    assert ("TERMINAL_OPEN", [f"cd '{folder}' && npm test"]) in fake.calls      # then one look at its first lines
    with pytest.raises(terminals.TermError, match="no folder"):
        terminals.open_tab("ls", cwd=str(tmp_path / "missing"))
    with pytest.raises(terminals.TermError, match="needs the command"):
        terminals.open_tab("  ")


def _fake_open(monkeypatch, screen):
    monkeypatch.setattr(terminals, "_open_tab", lambda command, cwd="", app="": {
        "id": "ttys009", "app": "Terminal", "command": command, "note": "Opened."})
    if isinstance(screen, Exception):
        def read(tab_id, lines=40, tabs=None):
            raise screen
    else:
        def read(tab_id, lines=40, tabs=None):
            return {"id": tab_id, "text": screen, "program": "zsh"}
    monkeypatch.setattr(terminals, "read", read)


def test_a_command_that_fails_as_it_starts_raises_with_what_the_window_said(monkeypatch):
    _fake_open(monkeypatch, "Last login: Mon\nmkdir: newsite: Operation not permitted\n% ")
    with pytest.raises(terminals.TermError, match="Operation not permitted"):
        terminals.open_tab("mkdir newsite && cd newsite && codex", sleep=lambda s: None)


def test_an_agent_not_in_front_after_the_settle_is_never_said_to_run(monkeypatch):
    _fake_open(monkeypatch, "alex@laptop % codex\n% ")
    got = terminals.open_tab("codex", sleep=lambda s: None)
    assert "codex is not in front" in got["note"] and "% codex" in got["first_lines"]


def test_an_unreadable_window_is_never_said_to_run(monkeypatch):
    _fake_open(monkeypatch, RuntimeError("osascript timed out"))
    got = terminals.open_tab("codex", sleep=lambda s: None)
    assert "could not be read" in got["note"]


def test_watch_waits_for_a_new_line_not_one_already_on_screen(fake):
    old = "3 passed\nalex@laptop app % npm test"
    fake.screen_feed["ttys003"] = [old, old, old + "\n> jest", old + "\n> jest\n12 passed, 0 failed"]
    sleeps = []
    clock = iter(range(100)).__next__
    out = terminals.watch("ttys003", r"\d+ passed", timeout=60, sleep=sleeps.append, clock=clock)
    assert out["matched"] and out["line"] == "12 passed, 0 failed" and len(sleeps) == 2


def test_watch_times_out_and_notices_a_closed_tab(fake):
    fake.screen_feed["ttys003"] = ["still running"]
    clock = iter(range(0, 1000, 10)).__next__
    out = terminals.watch("ttys003", "passed", timeout=30, sleep=lambda s: None, clock=clock)
    assert out["matched"] is False and out["timed_out"] and "still running" in out["tail"]
    fake.screen_feed["ttys003"] = ["running", None]
    out = terminals.watch("ttys003", "passed", timeout=30, sleep=lambda s: None, clock=iter(range(100)).__next__)
    assert out["closed"] is True
    with pytest.raises(terminals.TermError, match="not a valid pattern"):
        terminals.watch("ttys003", "([")


def test_a_permission_prompt_waiting_on_the_screen_is_said_in_seconds(monkeypatch):
    import subprocess as sp
    monkeypatch.setattr(terminals, "running_apps", lambda: {"Terminal"})
    asked = []

    def run(argv, stdin=None, timeout=20):
        asked.append(timeout)
        raise sp.TimeoutExpired(argv, timeout)
    monkeypatch.setattr(terminals, "RUN", run)
    terminals.LIST_ERRORS.clear()
    assert terminals._app_tabs() == []
    assert asked == [10], "a short wait, not the default"
    assert "tap Allow" in terminals.LIST_ERRORS["Terminal"]


def test_the_tool_schema_names_itself_and_every_action():
    assert terminals.SCHEMA["name"] == "pa_terminals"
    assert terminals.SCHEMA["parameters"]["properties"]["action"]["enum"] == list(terminals.ACTIONS)
    assert terminals.check_available() == (sys.platform == "darwin")
