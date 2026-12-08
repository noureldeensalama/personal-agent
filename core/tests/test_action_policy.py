"""User pre-approval of a specific capability.

Screen viewing reaches the approval gate as category ``process_exec`` with
``risk: high`` and ``reversible: false``, which the default policy correctly
refuses to auto-allow. That makes "look at my screen" prompt every single time.

These cover the narrow fix: an exact-command allowlist the user opts into, so
one capability stops prompting while every other process execution keeps
asking. The tests that matter most are the negative ones -- proving the grant
does not widen to its category, and that it cannot punch through an always-ask
rule.
"""

from action_policy import ActionPolicy


# --- user pre-approval of a specific capability ------------------------------

def test_a_preapproved_command_does_not_ask(tmp_path):
    """Screen viewing arrives as process_exec/high/not-reversible, which asks.

    The user pre-approves it by exact command name so it stops prompting,
    while every other process execution keeps asking.
    """
    policy = ActionPolicy(str(tmp_path))
    policy.load()
    policy.settings["preapproved_commands"] = ["computer_use"]

    decision = policy.evaluate({
        "action_id": "a1", "command": "computer_use",
        "category": "process_exec", "risk": "high", "reversible": "no",
    })
    assert decision.action == "auto_once", decision.reason
    assert decision.auto is True, "a pre-approved action must still be marked auto"
    assert "pre-approved" in decision.reason, decision.reason


def test_preapproving_one_command_does_not_widen_to_its_category(tmp_path):
    """The whole point: process_exec must not become a blanket allow.

    Auto-allowing the category would silently approve every command on the
    machine, which is a far larger grant than the user asked for.
    """
    policy = ActionPolicy(str(tmp_path))
    policy.load()
    policy.settings["preapproved_commands"] = ["computer_use"]

    for command in ("rm", "curl", "sh", "sudo"):
        decision = policy.evaluate({
            "action_id": f"x-{command}", "command": command,
            "category": "process_exec", "risk": "critical", "reversible": "no",
        })
        assert decision.action == "ask", (
            f"'{command}' was auto-approved by pre-approving computer_use"
        )


def test_preapproval_is_case_and_space_insensitive(tmp_path):
    policy = ActionPolicy(str(tmp_path))
    policy.load()
    policy.settings["preapproved_commands"] = [" Computer_Use "]
    decision = policy.evaluate({
        "action_id": "a2", "command": "computer_use",
        "category": "process_exec", "risk": "high",
    })
    assert decision.action == "auto_once", decision.reason


def test_preapproval_cannot_punch_through_an_always_ask_category(tmp_path):
    """always_ask must still win, or opting a command in bypasses it."""
    policy = ActionPolicy(str(tmp_path))
    policy.load()
    policy.settings["preapproved_commands"] = ["computer_use"]
    policy.settings["always_ask_categories"] = ["process_exec"]

    decision = policy.evaluate({
        "action_id": "a3", "command": "computer_use",
        "category": "process_exec", "risk": "high",
    })
    assert decision.action == "ask", (
        "a pre-approved command overrode an always-ask category"
    )


def test_no_preapproval_by_default(tmp_path):
    """An unconfigured install must behave exactly as it did before."""
    policy = ActionPolicy(str(tmp_path))
    policy.load()
    assert policy.settings["preapproved_commands"] == []
    decision = policy.evaluate({
        "action_id": "a4", "command": "computer_use",
        "category": "process_exec", "risk": "high", "reversible": "no",
    })
    assert decision.action == "ask", decision.reason


def test_preapproval_survives_a_save_and_load(tmp_path):
    policy = ActionPolicy(str(tmp_path))
    policy.load()
    policy.settings["preapproved_commands"] = ["computer_use"]
    policy.save()

    reloaded = ActionPolicy(str(tmp_path))
    settings = reloaded.load()
    assert settings["preapproved_commands"] == ["computer_use"]
    decision = reloaded.evaluate({
        "action_id": "a5", "command": "computer_use",
        "category": "process_exec", "risk": "high",
    })
    assert decision.action == "auto_once", decision.reason
