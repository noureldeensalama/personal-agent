"""How loud a phone message is: urgent and needs-you buzz; quiet kinds go silent; about 6 buzzes a day outside
urgent, the rest silent. Every text here is invented."""
import time

import pytest

import phone_policy as pp


def T(hour, minute=0, day=10):
    return time.mktime((2026, 11, day, hour, minute, 0, 0, 0, -1))


NOON = T(12)
NEWS = "Alex finished the draft at 08:10 and asked for a review before Friday."
OK_BUTTONS = [[("✅ Approve", "approve", ""), ("❌ Deny", "deny", "")]]


@pytest.fixture(autouse=True)
def _awake(monkeypatch, tmp_path):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "support"))
    monkeypatch.setattr(pp, "hush", lambda now: "")


# ---- the one table ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind,level", [
    ("alarm", "urgent"), ("reminder", "urgent"),
    ("approval", "needs_you"), ("blocked", "needs_you"), ("bedtime", "needs_you"), ("break", "needs_you"),
    ("job_alert", "needs_you"),
    ("brief", "quiet"), ("wrap", "quiet"), ("weekly", "quiet"), ("task", "quiet"), ("task_progress", "quiet"),
    ("note", "quiet"), ("job:notes", "quiet"), ("digest", "quiet"),
])
def test_each_kind_has_one_level(kind, level):
    assert pp.level(kind) == level


def test_a_kind_nobody_mapped_still_buzzes():
    assert pp.level("something new") == "needs_you"


def test_an_emergency_is_urgent_whatever_its_kind():
    assert pp.level("task", emergency=True) == "urgent"


def test_a_quiet_message_with_buttons_needs_the_user():
    """Every notification with an action is one the user must see."""
    assert pp.level("task", buttons=[[("🛑 Stop", "stop", "t-1")]]) == "needs_you"


# ---- the budget --------------------------------------------------------------------------------------------------------
def test_the_budget_is_six_until_the_user_changes_it(tmp_path):
    settings = str(tmp_path / "phone-settings.json")
    assert pp.buzz_budget(settings) == 6
    assert pp.set_buzz_budget(3, settings) == 3
    assert pp.buzz_budget(settings) == 3


@pytest.mark.parametrize("bad", [-1, 51, "6", 2.5, None])
def test_a_budget_out_of_range_is_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        pp.set_buzz_budget(bad, str(tmp_path / "phone-settings.json"))


def test_the_budget_runs_out_and_comes_back_the_next_day(tmp_path):
    path = str(tmp_path / "phone-budget.json")
    assert [pp.take_buzz(NOON, path, budget=2) for _ in range(3)] == [True, True, False]
    assert pp.take_buzz(T(9, day=11), path, budget=2) is True


# ---- the gate with levels on -------------------------------------------------------------------------------------------
class Phone:
    def __init__(self):
        self.out = []

    def send(self, text, buttons=None, silent=False):
        self.out.append((text, buttons, silent))
        return True


def gate(tmp_path, budget=6):
    phone = Phone()
    settings = tmp_path / "phone-settings.json"
    pp.set_buzz_budget(budget, str(settings))
    g = pp.Gate(phone.send, path=str(tmp_path / "phone-held.json"), brief_at="09:00",
                budget_path=str(tmp_path / "phone-budget.json"), settings_path=str(settings))
    return g, phone


def test_a_quiet_kind_goes_now_but_silent(tmp_path):
    g, phone = gate(tmp_path)
    assert g.push("task", "Task 2 finished: the report is in Documents.", now=NOON) == "now"
    assert phone.out == [("Task 2 finished: the report is in Documents.", None, True)]


def test_urgent_always_buzzes_and_never_spends_the_budget(tmp_path):
    g, phone = gate(tmp_path, budget=1)
    for _ in range(4):
        g.push("alarm", "The backup drive is gone.", now=NOON)
    assert all(not silent for _t, _b, silent in phone.out) and len(phone.out) == 4
    g.push("status", NEWS, now=NOON)
    assert phone.out[-1][2] is False, "the budget was still whole"


def test_over_budget_a_message_with_buttons_still_goes_but_silent(tmp_path):
    """An approval held for the digest would time out: it goes now, without the buzz."""
    g, phone = gate(tmp_path, budget=1)
    g.push("approval", "Task 1 needs your OK to delete the build folder", OK_BUTTONS, now=NOON)
    assert g.push("approval", "Task 2 needs your OK to send", OK_BUTTONS, now=NOON) == "now"
    assert [silent for _t, _b, silent in phone.out] == [False, True]


def test_what_the_user_asked_for_does_not_spend_the_budget(tmp_path):
    g, phone = gate(tmp_path, budget=1)
    g.push("status", "Here are the 3 files", [[("🛑 Stop", "stop", "t-1")]], asked=True, now=NOON)
    g.push("status", NEWS, now=NOON)
    assert [silent for _t, _b, silent in phone.out] == [False, False]


def test_a_reply_to_the_users_own_message_is_never_held_nor_counted(tmp_path):
    g, phone = gate(tmp_path, budget=0)
    assert g.push("reply", "Saving 2.", now=NOON) == "now"
    assert phone.out == [("Saving 2.", None, False)]


@pytest.mark.parametrize("kind", ["bedtime", "break"])
def test_over_budget_a_message_with_a_moment_goes_now_but_silent(tmp_path, kind):
    """A break nudge in the afternoon digest would come too late to matter."""
    g, phone = gate(tmp_path, budget=0)
    assert g.push(kind, "Time for a short break: you have been at it for 90 minutes.", now=NOON) == "now"
    assert phone.out[-1][2] is True


def test_the_digest_itself_is_silent(tmp_path):
    g, phone = gate(tmp_path)
    g.push("note", "While you were away:\n" + NEWS, now=NOON)
    assert g.flush(now=T(15, 1)) == 1
    assert phone.out[0][2] is True


def test_without_a_budget_the_gate_sends_as_before(tmp_path):
    out = []
    g = pp.Gate(lambda text, buttons=None: out.append(text), path=str(tmp_path / "phone-held.json"))
    g.push("task", "Task 2 finished.", now=NOON)
    assert out == ["Task 2 finished."]


# ---- what was held in the night keeps its buzz; no-kind messages never reach the digest ----------------------------
def test_a_reminder_held_in_the_night_buzzes_the_morning_message(tmp_path):
    """A reminder at 03:00 waits for 08:00; it would buzz by day, so the morning message buzzes too."""
    g, phone = gate(tmp_path)
    assert g.push("reminder", "Reminder: call the bank", now=T(3)) == "hold"
    assert g.flush(now=T(8, 1)) == 1
    assert phone.out[0][0].startswith("🌅 While you slept:") and phone.out[0][2] is False


def test_an_approval_card_held_in_the_night_buzzes_once(tmp_path):
    g, phone = gate(tmp_path)
    g.push("task", "Task 2 finished: the report is in Documents.", now=T(2))
    g.push("approval", "Task 1 needs your OK to send", OK_BUTTONS, now=T(3))
    assert g.flush(now=T(8, 1)) == 2
    assert [silent for _t, _b, silent in phone.out] == [False, True], "the digest buzzes, the card after it does not"


def test_a_held_card_alone_buzzes_itself(tmp_path):
    g, phone = gate(tmp_path)
    bound = [[("✅ Approve", "approve", "ok1a2b3c4d5e"), ("❌ Deny", "deny", "ok1a2b3c4d5e")]]   # names its approval
    g.push("approval", "Task 1 needs your OK to send", bound, now=T(3))
    assert g.flush(now=T(8, 1)) == 1
    assert phone.out == [("Task 1 needs your OK to send", bound, False)]


def test_a_night_of_only_quiet_things_arrives_silent(tmp_path):
    g, phone = gate(tmp_path)
    g.push("task", "Task 2 finished: the report is in Documents.", now=T(3))
    g.push("note", "While you were away:\n" + NEWS, now=T(4))
    g.flush(now=T(8, 1))
    assert phone.out and all(silent for _t, _b, silent in phone.out)


@pytest.mark.parametrize("kind", ["", "something new", "blocked", "approval"])
def test_over_budget_a_message_that_needs_the_user_goes_now_but_silent(tmp_path, kind):
    """Over budget, a kindless message or a blocked task still goes now, only without the buzz."""
    g, phone = gate(tmp_path, budget=0)
    assert g.push(kind, "I never answered your last message: say it again.", now=NOON) == "now"
    assert phone.out == [("I never answered your last message: say it again.", None, True)]
    assert pp.load(str(tmp_path / "phone-held.json")) == []


def test_a_buzz_that_did_not_go_is_not_spent(tmp_path):
    """An outage must not spend the day's budget on messages that never arrived."""
    settings = tmp_path / "phone-settings.json"
    pp.set_buzz_budget(1, str(settings))
    out = []
    g = pp.Gate(lambda text, buttons=None, silent=False: out.append(silent) or False,
                path=str(tmp_path / "phone-held.json"), budget_path=str(tmp_path / "phone-budget.json"),
                settings_path=str(settings))
    g.push("status", NEWS, now=NOON)
    g.push("status", NEWS, now=NOON + 60)
    assert out == [False, False], "the first did not go, so the second still had the buzz"


def test_a_job_alert_spends_one_buzz_of_the_day_while_there_is_budget(tmp_path):
    """A failure a scheduled job found goes now, from the day's budget like any needs-you message."""
    g, phone = gate(tmp_path, budget=pp.BUZZ_BUDGET)
    assert g.push("job_alert", "⚠️ CI minutes ran out, so tomorrow's runs fail", now=NOON) == "now"
    assert phone.out == [("⚠️ CI minutes ran out, so tomorrow's runs fail", None, False)]
    assert pp.take_buzz(NOON, str(tmp_path / "phone-budget.json"), budget=pp.BUZZ_BUDGET) is True
    for _ in range(pp.BUZZ_BUDGET - 2):          # one went to the alert, one just above: the rest are left
        assert pp.take_buzz(NOON, str(tmp_path / "phone-budget.json"), budget=pp.BUZZ_BUDGET) is True
    assert pp.take_buzz(NOON, str(tmp_path / "phone-budget.json"), budget=pp.BUZZ_BUDGET) is False, "it was counted"


def test_over_budget_a_job_alert_still_goes_now_but_silent_and_is_not_held(tmp_path):
    g, phone = gate(tmp_path, budget=0)
    assert g.push("job_alert", "⚠️ CI minutes ran out, so tomorrow's runs fail", now=NOON) == "now"
    assert [silent for _t, _b, silent in phone.out] == [True]
    assert pp.load(str(tmp_path / "phone-held.json")) == []


def test_once_the_days_buzzes_are_spent_a_job_alert_goes_silent(tmp_path):
    g, phone = gate(tmp_path, budget=pp.BUZZ_BUDGET)
    for i in range(pp.BUZZ_BUDGET):
        g.push("status", f"Note {i}: {NEWS}", now=NOON)
    assert g.push("job_alert", "⚠️ A paid rerun did not run", now=NOON) == "now"
    assert [silent for _t, _b, silent in phone.out] == [False] * pp.BUZZ_BUDGET + [True]
