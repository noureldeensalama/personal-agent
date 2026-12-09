"""Which shell lines only look: the approval hook asks before anything else, so a wrong "read-only" is a hole."""
import os

import pytest

from personal_agent import readonly_shell as ro

PLUGIN_BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")


@pytest.mark.parametrize("command", [
    "ls -la", "ls -la ~/Desktop && cat notes.txt | grep -c x", "cat a | grep b | head -5", "ls 2>&1 | head",
    "ls >/dev/null 2>&1", "jq -r '.[] | .name' f.json", "find . -name '*.md'",
    "git status", "git -C /tmp/repo log --oneline -5", "git diff HEAD~1", "git remote -v", "git config --get user.name",
    "sort -rn counts.txt | uniq -c", "uniq a", "date +%s", "hostname", "wc -l < input.txt", "cd /tmp && ls",
    "/bin/ls /tmp", "defaults read com.apple.dock", "mdfind -name report", "du -sh ~/Downloads",
    "echo 'a | b; c > d'", "grep -E 'x|y' log",
    "today3", "terms list", "terms read ttys001 --lines 20", "services check", "pa-switch list",
    f"{PLUGIN_BIN}/terms list",
])
def test_lines_that_only_look(command):
    assert ro.is_read_only(command) is True, command


@pytest.mark.parametrize("command", [
    "", "   ", "rm notes.txt", "ls && python3 x.py", "ls & rm x", "ls > out.txt", "ls >> out.txt", "ls &> out.txt",
    "ls 2> errors.txt", "ls >| out.txt", "echo hi | tee f", "echo $(rm x)", "cat `which ls`", "cat <(rm x)",
    "sudo ls", "sort -o out in", "sort -rno out in", "sort --output=out in", "uniq in out", "date -s 12:00",
    "hostname evil", "find . -delete", "find . -exec rm {} +", "find . -fprint out", "sed -i '' s/a/b/ f",
    "sed -n 'w out.txt' in", "awk '{print > \"f\"}' in", "xargs rm < list", "git push", "git commit -m x",
    "git branch new", "git remote add origin https://example.com/r.git", "git config user.name x",
    "git diff --output=patch.txt", "defaults write com.example key value", "curl -s https://example.com",
    "open https://example.com", "ls 'unclosed", "./ls", "~/bin/ls", "$B/terms list", "env rm x",
    "terms type ttys001 hi", "terms key ttys001 enter", "today3 done 1", "pa-switch off x --why y",
    "bash -c 'ls'", "ls\nrm x", "printenv",
    # a VAR= prefix can point a looking command at a program (GIT_EXTERNAL_DIFF, PAGER, LD_PRELOAD)
    "FOO=1 ls 2>/dev/null", "GIT_EXTERNAL_DIFF=./x git diff",
    # options that make a looking command run a program
    "rg --pre ./script foo", "rg --pre=./script foo", "git -c core.pager=./script log", "git --config-env=a=B log",
    "git grep -O foo", "git diff --ext-diff", "sort --compress-program=./script f", "defaults export com.example out",
])
def test_lines_that_may_change_something(command):
    assert ro.is_read_only(command) is False, command


def test_shell_parts_keeps_quoted_pipes_together():
    parts, bare, soft = ro.shell_parts("cat f | jq -r '.[]? | \"\\(.n): \\(.text)\"' | head -20")
    assert len(parts) == 3 and "jq" in parts[1]
    assert ro.shell_parts("echo 'never closed") is None


def test_own_verb_skips_redirects():
    assert ro.own_verb(["today3", "2>&1"]) == ""
    assert ro.own_verb(["terms", "2>/dev/null", "list"]) == "list"
    assert ro.own_verb(["terms", "--help"]) == "help"


@pytest.mark.parametrize("tool,args,changes", [
    ("read_file", {"path": "x"}, False),
    ("search_files", {}, False),
    ("pa_research", {"query": "x"}, False),
    ("pa_look_at_screen", {}, False),
    ("computer_use", {"action": "capture"}, False),
    ("computer_use", {"action": "list_windows"}, False),
    ("computer_use", {"action": "click"}, True),
    ("computer_use", {"action": "type"}, True),
    ("computer_use", {"action": "something_new"}, True),
    ("process_manage", {"action": "poll"}, False),
    ("process_manage", {"action": "kill"}, True),
    ("pa_memory", {"action": "read"}, False),
    ("pa_memory", {"action": "save"}, True),
    ("pa_terminals", {"action": "list"}, False),
    ("pa_terminals", {"action": "type"}, True),
    ("pa_files", {"action": "find"}, False),
    ("pa_files", {"action": "move"}, True),
    ("pa_task", {"action": "status"}, False),
    ("pa_task", {"action": "start"}, True),
    ("terminal", {"command": "ls"}, False),
    ("terminal", {"command": "rm x"}, True),
    ("write_file", {}, True),
    ("patch", {}, True),
    ("browser_click", {}, True),
    ("a_tool_added_next_year", {}, True),
])
def test_what_a_tool_call_changes(tool, args, changes):
    assert ro.changes(tool, args) is changes
    assert ro.changes(tool, None) is ro.changes(tool, {})
