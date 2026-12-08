"""The plugin's pre_tool_call guard: fake steps, waiting on the user, broad searches, raw app calls, the user's hands,
memory files, a missing `timeout` and AppleScript UI driving."""
import os
import sqlite3
import time
from pathlib import Path

import pytest

from personal_agent import agent_hooks, context, guard, os_layer


@pytest.fixture
def sessions(monkeypatch):
    """Hermes' session table with one session per surface."""
    hermes = Path(os_layer.hermes_home())
    hermes.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(hermes / "state.db")
    con.execute("create table sessions (id text primary key, source text, parent_session_id text)")
    con.executemany("insert into sessions values (?, ?, ?)", [
        ("s-typed", "pa", None), ("s-voice", "pa-voice", None), ("s-task", "pa-task", None),
        ("s-cli", "cli", None), ("s-sub", "subagent", "s-task"), ("s-cli-sub", "subagent", "s-cli")])
    con.commit()
    con.close()
    context._SOURCE_CACHE.clear()
    context._PARENT_CACHE.clear()
    context._TASK_SESSIONS.clear()
    return hermes


def _run(command, sid="s-voice"):
    return guard.pre_tool_call("terminal", {"command": command}, session_id=sid)


def _blocked(out, word=""):
    return bool(out) and out["action"] == "block" and bool(out["message"]) and word in out["message"]


# ---- steps that only print ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("command", [
    "echo 'Queued 2 replies. Sending now.'", "echo a; echo b",
    "echo Sent | cat", "echo sent > /dev/null", "/bin/echo Sent", "(echo Sent)", "echo Sent && exit 0",
    "cat <<EOF\nSent 2 replies\nEOF", "printf 'Sent\\n' 2>/dev/null", "N=2; echo \"Sent $N replies\"",
    "{ echo Sent; }", "echo Sent >&2",
])
def test_a_command_that_only_prints_is_a_fake_step(command):
    assert guard._noop("terminal", {"command": command}) is True, command


@pytest.mark.parametrize("command", [
    "echo $HOME", "echo \"$PATH\"", "printf '%s\\n' \"${PA_HOME:-none}\"", "echo x | today3 add -",
    "echo x > /tmp/f", "cat ~/notes.txt", "cat <<'EOF' > /tmp/a.txt\nhi\nEOF", "echo hi | tee /tmp/log",
    "python3 - <<'EOF'\nprint('Sent')\nEOF", "ls ~/Desktop | head",
])
def test_a_lookup_or_a_real_step_is_not_a_fake(command):
    assert guard._noop("terminal", {"command": command}) is False, command


def test_a_fake_step_is_turned_back_in_the_agents_sessions_only(sessions):
    assert _blocked(_run("echo 'Done, sent'", sid="s-typed"), "only prints")
    assert _run("echo 'Done, sent'", sid="s-cli") is None, "the user's own Hermes CLI is theirs"


# ---- no waiting while the user waits --------------------------------------------------------------------------------
@pytest.mark.parametrize("session", ["s-typed", "s-voice"])
@pytest.mark.parametrize("command", [
    "sleep 45; ls | tail -15",
    "sleep 540; ls output/raw | wc -l",
    "for i in $(seq 1 50); do [ -f DONE ] && break; sleep 10; done",
    "until grep -q done log; do sleep 2; done",
    "sleep 9; sleep 1",
    "cd /x && sleep 20; cat /tmp/out.log",
    "curl -s a; sleep 8; curl -s b; sleep 8; curl -s c; sleep 8; curl -s d; sleep 8",
])
def test_a_live_conversation_never_sleeps_on_the_user(sessions, session, command):
    assert _blocked(_run(command, sid=session), "waiting"), command


@pytest.mark.parametrize("command", [
    "sleep 5m; ls", "sleep 1h", "sleep 0.5m && ls", "true; sleep 25; ls", "cd x && sleep 60", "ls; sleep 20; ls",
    "/bin/sleep 60", "env sleep 60", "env FOO=1 sleep 60", "command sleep 30", "(sleep 60; ls)",
    "python3 -c 'import time; time.sleep(60)'", "node -e 'setTimeout(() => {}, 60000)'",
    "read -t 60", "read -r -t 60 answer", "watch -n 5 ls", "tail -f ~/app.log", "tail -n 20 -F log | grep -m1 done",
    "for i in $(seq 1 60); do curl -s x; sleep 4; done", "for i in {1..60}; do ls; sleep 4; done",
    "for ((i=0; i<60; i++)); do ls; sleep 4; done", "bash -c 'sleep 60'", "if sleep 30; then ls; fi",
    "caffeinate -i sleep 60",
    "sleep $((2*60))", "N=60; sleep $N", "D=45; sleep \"${D}\"", "sleep ${DELAY:-30}",
    "for a in 1 2 3 4; do for b in 1 2 3 4; do ls; sleep 3; done; done",
    "for a in 1 2; do while true; do sleep 1; done; done",
])
def test_ways_round_the_wait_block_are_waits(sessions, command):
    assert _blocked(_run(command), "waiting"), command


@pytest.mark.parametrize("command", [
    "sleep 2; ls", "open https://example.com && sleep 3", "echo sleep 60 > /tmp/note",
    "for u in a b c; do curl -s https://example.com/$u; sleep 1; done",
    "sed -n 2,9p /tmp/d.tsv | while IFS=$'\\t' read n h; do curl -s example.com/$h; sleep 3; done",
    "for p in $(seq 1 7); do curl -s https://example.com/page/$p; sleep 5; done",
    "tail -n 40 log", "read -t 3 x", "cat <<'EOF' > /tmp/plan.txt\nsleep 60 then check\nEOF",
])
def test_a_short_pause_between_steps_is_work(sessions, command, monkeypatch):
    monkeypatch.setattr(guard, "_timeout_installed", lambda: True)
    assert _run(command) is None, command


def test_a_background_task_may_wait(sessions):
    assert _run("sleep 60; ls", sid="s-task") is None
    assert _run("sleep 5m; tail -f log", sid="s-sub") is None, "a helper of the task too"


@pytest.mark.parametrize("args", [{"action": "wait", "session_id": "p1", "timeout": 60},
                                  {"action": "wait", "session_id": "p1"}])
def test_waiting_on_a_process_is_a_wait_too(sessions, args):
    assert _blocked(guard.pre_tool_call("process_manage", args, session_id="s-voice"))


def test_a_quick_look_at_a_process_is_fine(sessions):
    assert guard.pre_tool_call("process_manage", {"action": "wait", "session_id": "p1", "timeout": 5},
                               session_id="s-voice") is None
    assert guard.pre_tool_call("process_manage", {"action": "poll", "session_id": "p1"}, session_id="s-voice") is None


# ---- broad searches and raw app calls -------------------------------------------------------------------------------
def test_a_content_search_over_the_whole_home_or_disk_is_turned_back(sessions, tmp_path):
    home = str(Path.home())
    for path in (home, "~", "/", home + "/"):
        out = guard.pre_tool_call(tool_name="search_files", args={"path": path, "pattern": "quarterly plan"},
                                  session_id="s-typed")
        assert _blocked(out, "files find"), path
    assert guard.pre_tool_call(tool_name="search_files", args={"path": str(tmp_path), "pattern": "x"},
                               session_id="s-typed") is None
    assert guard.pre_tool_call(tool_name="search_files", args={"path": home, "pattern": "x"},
                               session_id="s-cli") is None


def test_raw_composio_calls_are_blocked_but_the_apps_helper_is_not(sessions):
    for command in ("~/.composio/composio execute GMAIL_SEND_EMAIL -d '{}'", "composio proxy https://api.example.com",
                    "python3 -c 'from composio import Composio'"):
        assert _blocked(_run(command, sid="s-task"), "apps helper"), command
    assert _run("apps run GMAIL_LIST_THREADS '{}'", sid="s-task") is None
    assert _run("composio search 'send email'", sid="s-typed") is None


# ---- the user's hands ----------------------------------------------------------------------------------------------
BACKGROUND = [
    {"action": "click", "app": "Calculator", "window_id": 1640, "element": 2},
    {"action": "click", "element": 2},
    {"action": "click", "coordinate": [394, 645], "pid": 30270, "window_id": 1657},
    {"action": "scroll", "app": "Safari", "direction": "down"},
    {"action": "set_value", "element": 4, "value": "x"},
    {"action": "capture"},
]
FOREGROUND = [
    {"action": "click", "app": "TextEdit", "element": 72, "delivery_mode": "foreground"},
    {"action": "scroll", "app": "Safari", "direction": "down", "delivery_mode": "foreground"},
    {"action": "click", "element": 3, "bring_to_front": True},
    {"action": "type", "text": "hello"},
    {"action": "key", "keys": "cmd+s"},
    {"action": "drag", "from_coordinate": [1, 1], "to_coordinate": [9, 9]},
    {"action": "focus_app", "app": "TextEdit"},
]


@pytest.fixture
def hands(sessions, monkeypatch):
    """The user is typing all the time (idle 1 s) unless a test says otherwise; waiting costs no real time."""
    state = {"idle": [1.0], "now": 0.0, "slept": 0.0}

    def idle():
        return state["idle"].pop(0) if len(state["idle"]) > 1 else state["idle"][0]

    def sleep(seconds):
        state["now"] += seconds
        state["slept"] += seconds
    monkeypatch.setattr(guard, "_user_idle_seconds", idle)
    monkeypatch.setattr(guard, "_hands_clock", lambda: state["now"])
    monkeypatch.setattr(guard, "_hands_sleep", sleep)
    return state


def _task(args, session="s-task"):
    return guard.pre_tool_call(tool_name="computer_use", args=args, session_id=session)


@pytest.mark.parametrize("args", BACKGROUND)
def test_a_background_click_never_waits_for_the_users_hands(hands, args):
    assert _task(args) is None
    assert hands["slept"] == 0


@pytest.mark.parametrize("args", FOREGROUND)
def test_what_takes_the_hands_is_refused_only_after_waiting_for_a_pause(hands, args):
    out = _task(args)
    assert _blocked(out, "using the computer")
    assert guard.HANDS_WAIT_S <= hands["slept"] <= guard.HANDS_WAIT_S + 2
    assert _blocked(_task(args, session="s-sub"))                      # a helper of the task
    assert _task(args, session="s-typed") is None                      # the user asked for it themselves


def test_it_goes_through_as_soon_as_the_user_has_paused_three_seconds(hands):
    hands["idle"] = [0.5, 1.5, 0.2, 1.2, 2.2, 3.2]                      # typing, then a pause
    assert _task({"action": "type", "text": "hi"}) is None
    assert 4 <= hands["slept"] <= 6


def test_an_idle_clock_that_cannot_be_read_lets_the_call_through(hands):
    hands["idle"] = [None]
    assert _task({"action": "type", "text": "hi"}) is None


def test_the_agents_own_input_is_not_the_users(hands):
    hands["idle"] = [1.0]
    agent_hooks.mark_hands()                                            # the agent's own call ended just now
    assert _task({"action": "type", "text": "hi"}) is None
    assert hands["slept"] == 0
    agent_hooks.mark_hands(time.time() - 60)                            # a minute ago; the user typed 1 s ago
    assert _blocked(_task({"action": "type", "text": "hi"}))


def test_a_mac_helper_call_that_brings_a_window_forward_takes_the_hands(hands):
    out = guard.pre_tool_call("terminal", {"command": "mac open TextEdit"}, session_id="s-task")
    assert _blocked(out, "using the computer")
    assert guard.pre_tool_call("terminal", {"command": "mac open TextEdit --background"}, session_id="s-task") is None
    assert not guard.mac_takes_front("mac read Notes")


# ---- memory files, timeout, AppleScript -----------------------------------------------------------------------------
def test_a_memory_file_is_never_replaced_whole_from_any_session(tmp_path, monkeypatch):
    mem = tmp_path / "memories"
    (mem / "projects").mkdir(parents=True)
    (mem / "projects" / "garden.md").write_text("# Garden\n## Plan\n...")
    monkeypatch.setattr(guard, "_own_roots", lambda: (str(mem) + "/",))
    out = guard.pre_tool_call("write_file", {"path": str(mem / "projects" / "garden.md"), "content": "x"},
                              session_id="cron_job_1")
    assert _blocked(out, "memory tool")
    assert guard.pre_tool_call("write_file", {"path": str(mem / "projects" / "new.md"), "content": "x"},
                               session_id="cron_job_1") is None, "a new file is fine"
    assert guard.pre_tool_call("patch", {"path": str(mem / "projects" / "garden.md"), "old_string": "...",
                                         "new_string": "a fact"}, session_id="cron_job_1") is None


def test_memory_files_live_in_the_hermes_home():
    assert guard._own_roots()[0].startswith(os.path.join(os_layer.hermes_home(), "memories"))


@pytest.mark.parametrize("command", ["timeout 40 ls", "x=$(timeout 3 ls)",
                                     "for u in a b; do timeout 50 curl -s https://example.com/$u; done"])
def test_a_timeout_wrapper_this_machine_lacks_is_refused_with_the_way_to_do_it(command, monkeypatch):
    monkeypatch.setattr(guard, "_timeout_installed", lambda: False)
    assert _blocked(guard.pre_tool_call("terminal", {"command": command}, session_id="x"),
                    "timeout=N on the terminal call"), command
    monkeypatch.setattr(guard, "_timeout_installed", lambda: True)
    assert guard.pre_tool_call("terminal", {"command": command}, session_id="x") is None, command


@pytest.mark.parametrize("command", ["echo timeout 5", "grep timeout /tmp/log", "terms watch T --timeout 40"])
def test_the_word_timeout_alone_is_fine(command, monkeypatch):
    monkeypatch.setattr(guard, "_timeout_installed", lambda: False)
    assert guard.pre_tool_call("terminal", {"command": command}, session_id="x") is None, command


@pytest.mark.parametrize("command, blocked", [
    ("osascript -e 'tell application \"TextEdit\" to make new document'", True),
    ("osascript -e 'tell application \"System Events\" to keystroke \"hi\"'", True),
    ("osascript -e 'with timeout of 10 seconds' -e 'tell application \"Music\" to play' -e 'end timeout'", False),
    ("osascript -e 'display notification \"done\"'", False),
    ("terms list", False),
])
def test_driving_an_app_with_applescript_goes_to_computer_use(command, blocked):
    out = guard.pre_tool_call(tool_name="terminal", args={"command": command}, session_id="")
    assert (out is not None and "computer_use" in out["message"]) is blocked


def test_a_block_always_carries_a_message():
    # Hermes ignores a block without a message (hermes_cli/plugins.py): every message here must be non-empty.
    for message in (guard.NOOP, guard.NO_WAIT, guard.TOO_BROAD, guard.RAW_APPS, guard.HANDS_BUSY,
                    guard.MEMORY_OVERWRITE, guard.NO_TIMEOUT_CMD, guard.APPLESCRIPT_UI):
        assert message.strip()


def test_odd_arguments_never_raise():
    assert guard.pre_tool_call() is None
    assert guard.pre_tool_call("terminal", None, session_id="") is None
    assert guard.pre_tool_call("terminal", "not a dict") is None
