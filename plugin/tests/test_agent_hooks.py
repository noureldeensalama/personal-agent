"""The agent's own desktop input is stamped, so the guard can tell it from the user's."""
import os
import time

from personal_agent import agent_hooks, os_layer


def _state():
    folder = os.path.join(os_layer.app_support(), "state")
    os.makedirs(folder, exist_ok=True)
    return folder


def test_a_desktop_action_is_stamped_when_it_ends():
    assert agent_hooks.hands_at() == 0.0
    assert agent_hooks.post_tool_call("computer_use", {"action": "type", "text": "hi"}) is None
    assert time.time() - agent_hooks.hands_at() < 5


def test_a_look_or_another_tool_is_not_stamped():
    agent_hooks.post_tool_call("computer_use", {"action": "capture"})
    agent_hooks.post_tool_call("terminal", {"command": "ls"})
    agent_hooks.post_tool_call("computer_use", None)
    assert agent_hooks.hands_at() == 0.0


def test_input_right_after_the_agents_action_is_the_agents():
    now = 1000.0
    agent_hooks.mark_hands(now - 1)
    assert agent_hooks.input_was_agent(idle=1.5, now=now)          # the input was 1.5 s ago, the action ended 1 s ago
    assert not agent_hooks.input_was_agent(idle=0.1, now=now + 30)  # the user typed long after the agent stopped


def test_no_stamp_means_the_input_was_the_users():
    assert not agent_hooks.input_was_agent(idle=0.5)


def test_a_broken_stamp_reads_as_none():
    with open(os.path.join(_state(), agent_hooks.HANDS_FILE), "w") as handle:
        handle.write("{not json")
    assert agent_hooks.hands_at() == 0.0
