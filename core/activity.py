"""What the agent is doing right now, in words a person would say.

Hermes reports a tool by its name ("terminal", "computer_use"). Showing that raw name reads as a hang;
seeing "Opening Calculator" or "Looking at the screen" while the model works is what makes a few seconds
of waiting feel like progress.
"""
import re

_COMPUTER_ACTIONS = (
    ("batch", "Working through several steps"),
    ("capture", "Looking at the screen"),
    ("double_click", "Clicking"),
    ("right_click", "Clicking"),
    ("middle_click", "Clicking"),
    ("click", "Clicking"),
    ("type", "Typing"),
    ("key", "Pressing keys"),
    ("scroll", "Scrolling"),
    ("drag", "Dragging"),
    ("set_value", "Setting a value"),
    ("focus_app", "Switching apps"),
    ("list_apps", "Checking what's open"),
    ("list_windows", "Checking what's open"),
    ("wait", "Waiting a moment"),
)

_TOOLS = {
    "memory": "Checking memory",
    "todo": "Updating the plan",
    "clarify": "Asking you something",
    "delegate_task": "Handing part of this to a helper",
    "look_at_screen": "Looking at your screen",
    "web_search": "Searching the web",
    "web_extract": "Reading a web page",
    "read_file": "Reading a file",
    "search_files": "Looking through files",
    "write_file": "Writing a file",
    "patch": "Editing a file",
    "process": "Checking a background job",
    "execute_code": "Running some code",
    "skill_view": "Reading a skill",
    "skills_list": "Looking up skills",
    "vision_analyze": "Looking at an image",
    "cronjob": "Setting up a schedule",
}


def _terminal(context):
    command = re.sub(r"\s*\+\s*\d+ commands?$", "", str(context or "").strip())
    match = re.match(r"open\s+(?:-[a-zA-Z]\s+)*(?:-a\s+)?\"?([A-Za-z0-9 ._+-]+?)\"?\s*$", command)
    if match and command.startswith("open -a"):
        return "Opening " + match.group(1).strip()
    if re.match(r"open\s+(?:-\S+\s+)*https?://", command):
        return "Opening a page"
    first = command.split(None, 1)[0] if command else ""
    if first == "osascript":
        return "Controlling an app"
    if first == "git":
        return "Checking git"
    if first in {"ls", "cat", "find", "grep", "rg", "head", "tail", "tree"}:
        return "Looking through files"
    if first in {"curl", "wget"}:
        return "Fetching something"
    if first in {"python", "python3", "node", "npm", "pip", "pip3", "cargo", "make"}:
        return "Running a script"
    return "Running a command"


def describe(name, context=""):
    """A short present-tense phrase for a tool call. Never empty, never raises."""
    try:
        tool = str(name or "").strip()
        if not tool:
            return ""
        if tool == "terminal":
            return _terminal(context)
        if tool == "computer_use":
            hint = str(context or "").strip().lower()
            for action, phrase in _COMPUTER_ACTIONS:
                if re.match(rf"{action}\b", hint):
                    if action == "capture":
                        target = hint[len("capture"):].strip()
                        if target and target not in ("som", "ax", "vision"):
                            return ("Looking at " + str(context).strip()[len("capture"):].strip())[:36]
                    return phrase
            return "Working on the screen"
        if tool.startswith("browser_"):
            return "Browsing"
        if tool in _TOOLS:
            return _TOOLS[tool]
        return "Using " + tool.replace("_", " ")
    except Exception:
        return "Working"
