"""The reply gate (personal_agent/reply_gate.py): a claimed outcome must be backed by a tool result of the same turn,
and a pure question for advice runs no actions. Every reply and tool result here is synthetic."""
import json

import pytest

from personal_agent import reply_gate as gate

QUEUED = "I've queued all 20 replies to go out."
SIGNUP = "A new customer just signed up for the newsletter."


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(gate, "_TURNS", {})
    monkeypatch.setattr(gate, "_read", lambda: {})


def call(tool, args, result, call_id="c1"):
    return [{"role": "assistant", "content": "", "tool_calls": [
                {"id": call_id, "function": {"name": tool, "arguments": json.dumps(args)}}]},
            {"role": "tool", "tool_call_id": call_id, "content": result}]


def shell(command, output, call_id="c1"):
    return call("terminal", {"command": command}, json.dumps({"output": output, "exit_code": 0}), call_id)


def kinds(text):
    return [c.kind for c in gate.claims(text)]


def bad(text, msgs=()):
    return [c.sentence for c in gate.unbacked(gate.claims(text), gate.evidence(list(msgs), 0))]


# ---- claims ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, kind", [
    (QUEUED, "send"),
    ("They're on their way.", "send"),
    ("All 20 are going out now.", "send"),
    ("Sent.", "send"),
    ("Both replies are posted.", "send"),
    ("I emailed Sam the invoice.", "send"),
    ("I sent it 5 minutes ago.", "send"),
    (SIGNUP, "event"),
    ("You have 2 new users.", "event"),
    ("Someone just paid for the yearly plan.", "event"),
    ("The backup is running now.", "running"),
    ("I've kicked off the import.", "running"),
    ("Done.", "done"),
    ("I've fixed the login page.", "done"),
    ("It's saved.", "done"),
    ("I deleted the old files.", "done"),
    ("Saved to memory: you like tea.", "memory"),
    ("I'll remember that.", "memory"),
])
def test_a_sentence_that_asserts_an_outcome_is_a_claim(text, kind):
    assert kinds(text) == [kind]


@pytest.mark.parametrize("text", [
    "I'll send them now.",
    "They are ready to send.",
    "Not sent yet.",
    "Nothing has posted.",
    "Shall I send them?",
    'Draft for Sam: "Sent you the deck, it landed well and we just signed up two partners."',
    "Here is the reply:\n> I've fixed it and sent the invoice.",
    "```\nDone. Sent. Posted.\n```",
    "Once it's done I'll tell you.",
    "If they are sent, you'll see them in your sent folder.",
    "Lined up 5, not sent.",
    "@sam_k posted a thread about pricing this morning.",
    "That thread was posted 3 hours ago.",
    "She replied yesterday.",
    "The email was sent on Monday.",
    "I have not verified this: I've queued all 20 replies to go out.",
    "It's queued, still unsent, and nothing goes out without your yes.",
    "Both are queued and wait for your send.",
])
def test_plans_negations_questions_and_quoted_drafts_are_not_claims(text):
    assert gate.claims(text) == []


def test_a_claim_keeps_its_own_sentence():
    found = gate.claims("Two things. " + QUEUED + " Shall I watch them?")
    assert [c.sentence for c in found] == [QUEUED]


def test_a_post_and_a_save_in_one_sentence_are_both_checked():
    assert sorted(kinds("I posted both and saved it as a rule.")) == ["memory", "send"]


# ---- evidence -------------------------------------------------------------------------------------------------------

def test_evidence_is_this_turns_tool_calls_only():
    earlier = call("pa_send_email", {"to": "sam@example.com"}, "Email sent to sam@example.com")
    now = shell("ls ~/Documents", "a.txt", call_id="c2")
    evs = gate.evidence(earlier + [{"role": "user", "content": "and now?"}] + now, len(earlier) + 1)
    assert [(e.tool, e.ok, e.kind) for e in evs] == [("terminal", True, "read")]


@pytest.mark.parametrize("result", [
    json.dumps({"output": "REFUSED", "exit_code": 0}),
    "Not done: approval is needed to send an email, and it was not given (denied).",
    json.dumps({"output": "BLOCKED", "exit_code": 0}),
    json.dumps({"ok": False, "why": "nothing to send"}),
    json.dumps({"output": "", "exit_code": 1}),
    "Tool failed: boom",
])
def test_a_refusal_or_failure_is_not_success_even_at_exit_zero(result):
    evs = gate.evidence(call("pa_send_email", {"to": "sam@example.com"}, result), 0)
    assert len(evs) == 1 and evs[0].ok is False


def test_a_send_a_change_and_a_read_are_told_apart():
    msgs = (shell("cat notes.md", "the notes") + call("pa_send_copy_open", {"text": "hi"}, "Copied", "c2")
            + call("pa_memory", {"action": "save", "text": "x"}, '{"ok": true}', "c3")
            + call("pa_memory", {"action": "read"}, "notes", "c4"))
    assert [(e.verb, e.kind) for e in gate.evidence(msgs, 0)] == [
        ("cat", "read"), ("pa_send_copy_open", "send"), ("pa_memory save", "change"), ("pa_memory read", "read")]


# ---- unbacked -------------------------------------------------------------------------------------------------------

def test_a_turn_with_no_tools_backs_no_outcome():
    assert bad("They're on their way.") == ["They're on their way."]
    assert bad("The backup is running now.") == ["The backup is running now."]


def test_a_denied_send_backs_nothing():
    denied = call("pa_send_email", {"to": "sam@example.com"}, "Not done: approval is needed to send an email.")
    assert bad("Sent.", denied) == ["Sent."]


def test_a_true_send_backed_by_a_successful_send_passes():
    sent = call("pa_send_email", {"to": "sam@example.com"}, 'Email sent to sam@example.com: "Invoice".')
    assert bad("Sent. I emailed Sam the invoice.", sent) == []


def test_lined_up_not_sent_backs_no_send():
    assert bad(QUEUED, shell("today3", "Lined up, not sent")) == [QUEUED]


def test_an_event_needs_a_read_that_shows_it():
    assert bad(SIGNUP, shell("cat signups.csv", "1 new user today: signed up 15:40, sam@example.com")) == []
    assert bad(SIGNUP, shell("cat notes.md", "groceries")) == [SIGNUP]


def test_done_needs_a_change_and_memory_needs_a_memory_save():
    assert bad("Done.", shell("cat notes.md", "page")) == ["Done."]
    assert bad("Done.", call("pa_memory", {"action": "save", "text": "x"}, "saved")) == []
    assert bad("Saved to memory.", call("pa_files", {"command": "move a b"}, "moved")) == ["Saved to memory."]
    assert bad("Saved to memory.", call("pa_memory", {"action": "save", "text": "x"}, "saved")) == []


def test_running_needs_a_start_or_a_read_that_shows_it():
    assert bad("The job is running now.", call("pa_task", {"action": "start", "goal": "g"}, "started t1")) == []
    assert bad("The job is running now.", call("pa_task", {"action": "status"}, "t1 running, 3 min")) == []
    assert bad("The job is running now.", call("pa_task", {"action": "status"}, "Nothing is running")) != []


def test_an_unbacked_sentence_is_marked_never_deleted():
    text = "Two things. I've emailed Sam. The rest is on screen."
    out = gate.mark_unverified(text, gate.unbacked(gate.claims(text), []))
    assert out == "Two things. " + gate.UNVERIFIED + "I've emailed Sam. The rest is on screen."


def test_a_claim_inside_a_table_row_is_named_under_the_table():
    text = "| Item | State |\n|---|---|\n| Invoice | I've emailed it to Sam |\n"
    out = gate.mark_unverified(text, gate.unbacked(gate.claims(text), []))
    assert "| Invoice | I've emailed it to Sam |" in out and out.rstrip().endswith(gate.UNVERIFIED + "the Invoice row above.")


# ---- advice turns ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said", [
    "So what do we do?", "should i raise the price?", "what do you think about the new landing page",
    "is it worth moving to the bigger plan", "why no replies", "what's next", "whats next",
])
def test_advice_questions(said):
    assert gate.intent(said) == "advice"


@pytest.mark.parametrize("said", [
    "send the report", "should i send it? yes send it", "what do we do? just do it", "post both",
    "should I post it? go ahead", "draft a reply to Sam",
])
def test_an_instruction_is_not_advice(said):
    assert gate.intent(said) == ""


def test_an_order_beside_a_question_is_not_advice():
    assert gate.intent("why are they refused? also send me the link for every comment") == ""
    assert gate.intent("should we post today? tell me what you think") == "advice"


@pytest.mark.parametrize("tool, args, outward", [
    ("pa_memory", {"action": "save", "fact": "x"}, False),
    ("terminal", {"command": "ls -la && cat notes.md | grep x"}, False),
    ("terminal", {"command": "rm -rf /tmp/x"}, True),
    ("terminal", {"command": "echo hi > /tmp/x"}, True),
    ("terminal", {"command": "curl -X POST https://example.com/x -d a=1"}, True),
    ("terminal", {"command": "files find notes"}, False),
    ("terminal", {"command": "files move a b"}, True),
    ("terminal", {"command": "pa-switch off x"}, True),
    ("pa_send_email", {"to": "sam@example.com"}, True),
    ("pa_send_copy_open", {"text": "hi", "url": "https://example.com"}, True),
    ("pa_files", {"command": "find taxes"}, False),
    ("pa_files", {"command": "files read ~/a.txt"}, False),
    ("pa_files", {"command": "move a b"}, True),
    ("process_manage", {"action": "kill", "session_id": "p1"}, True),
    ("process_manage", {"action": "poll", "session_id": "p1"}, False),
    ("pa_task", {"action": "start", "goal": "g"}, True),
    ("pa_task", {"action": "status"}, False),
    ("computer_use", {"action": "click", "element": 3}, True),
    ("computer_use", {"action": "capture"}, False),
    ("pa_terminals", {"action": "type", "text": "y"}, True),
    ("pa_terminals", {"action": "read"}, False),
    ("read_file", {"path": "x"}, False),
    ("web_search", {"query": "x"}, False),
    ("execute_code", {"code": "print(1)"}, True),          # unknown or new: fails closed
    ("mcp_mail_send", {"to": "x"}, True),
])
def test_only_outward_actions_wait_for_the_users_go(tool, args, outward):
    assert gate.advice_outward(tool, args) is outward


def test_an_advice_question_blocks_action_tools_for_that_turn():
    gate.note_user_turn("s1", "should we email Sam about the invoice?", "pa")
    held = gate.pre_tool_call("pa_send_email", {"to": "sam@example.com"}, session_id="s1")
    assert held["action"] == "block" and "asked a question" in held["message"]
    assert gate.pre_tool_call("terminal", {"command": "cat invoice.txt"}, session_id="s1") is None
    assert gate.pre_tool_call("pa_memory", {"action": "save"}, session_id="s1") is None


def test_an_execute_code_call_with_only_the_task_id_is_held_too():
    from personal_agent import context
    context.tool_session("s1", "task-9")
    gate.note_user_turn("s1", "should we email Sam?", "pa")
    assert gate.pre_tool_call("pa_send_email", {}, session_id="", task_id="task-9")["action"] == "block"


def test_other_turns_and_task_legs_run_actions():
    gate.note_user_turn("s1", "email Sam the invoice", "pa")
    assert gate.pre_tool_call("pa_send_email", {"to": "sam@example.com"}, session_id="s1") is None
    gate.note_user_turn("leg", "should we email Sam?", "pa-task")
    assert gate.pre_tool_call("pa_send_email", {"to": "sam@example.com"}, session_id="leg") is None


def test_the_advice_block_is_off_with_the_switch(monkeypatch):
    monkeypatch.setattr(gate, "_read", lambda: {"shape": False})
    gate.note_user_turn("s1", "should we email Sam?", "pa")
    assert gate.pre_tool_call("pa_send_email", {}, session_id="s1") is None


# ---- the reply ------------------------------------------------------------------------------------------------------

def test_the_final_reply_is_checked_against_the_calls_the_turn_made():
    gate.note_user_turn("s2", "email Sam the invoice", "pa")
    out = gate.transform("I have sent the email to Sam.", session_id="s2")
    assert out == gate.UNVERIFIED + "I have sent the email to Sam."
    gate.post_tool_call("pa_send_email", {"to": "sam@example.com"}, 'Email sent to sam@example.com: "Invoice".',
                        session_id="s2")
    assert gate.transform("I have sent the email to Sam.", session_id="s2") is None


def test_a_clean_reply_is_untouched_and_logs_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "_log_path", lambda: str(tmp_path / "gate.jsonl"))
    gate.note_user_turn("s3", "what's the capital of France", "pa")
    assert gate.transform("Paris.", session_id="s3") is None
    assert not (tmp_path / "gate.jsonl").exists()


def test_filler_and_an_echo_come_out():
    gate.note_user_turn("s4", "find the cheapest flight to Lisbon", "pa")
    out = gate.transform("You want the cheapest flight to Lisbon. The cheapest is Tuesday at 6:10, $89. "
                         "Let me know if you need anything else.", session_id="s4")
    assert out == "The cheapest is Tuesday at 6:10, $89."


def test_task_replies_a_turn_never_seen_and_a_switched_off_gate_pass_through(monkeypatch):
    gate.note_user_turn("leg", "tidy the downloads folder", "pa-task")
    assert gate.transform("Done.", session_id="leg") is None
    assert gate.transform("Done.", session_id="never-seen") is None
    gate.note_user_turn("s5", "tidy it", "pa")
    monkeypatch.setattr(gate, "_read", lambda: {"enabled": False})
    assert gate.transform("Done.", session_id="s5") is None


def test_the_gate_fails_open(monkeypatch):
    gate.note_user_turn("s6", "tidy it", "pa")

    def broken(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(gate, "check", broken)
    assert gate.transform("Done.", session_id="s6") is None


@pytest.mark.parametrize("text, cleaned", [
    ("Certainly! It's Tuesday.", "It's Tuesday."),
    ("It's Tuesday. Hope this helps!", "It's Tuesday."),
    ("It's Tuesday. What else can I help you with?", "It's Tuesday."),
    ("I couldn't confirm whether it shipped.", "I don't know yet whether it shipped."),
])
def test_style_clean(text, cleaned):
    assert gate.style_clean(text)[0] == cleaned


def test_a_reply_that_is_only_filler_stays_as_it_was():
    assert gate.style_clean("Let me know if you need anything.") == ("Let me know if you need anything.", [])


def test_settings_default_to_on(monkeypatch):
    assert gate.settings() == {"enabled": True, "truth": True, "shape": True}
    monkeypatch.setattr(gate, "_read", lambda: {"truth": False})
    assert gate.settings()["truth"] is False


def test_a_denied_or_failed_send_backs_no_sent_claim():
    from personal_agent import wording
    denied = json.dumps({"ok": False, "approved": False, "message": wording.not_approved("send this email", "denied")})
    failed = json.dumps({"ok": False, "approved": True, "message": wording.email_failed("the mail server said no")})
    went = json.dumps({"ok": True, "approved": True, "message": wording.email_sent("sam@example.com", "Hi")})
    assert gate._one("pa_send_email", {}, denied).ok is False
    assert gate._one("pa_send_email", {}, failed).ok is False
    sent = gate._one("pa_send_email", {}, went)
    assert sent.ok is True and sent.kind == "send"
