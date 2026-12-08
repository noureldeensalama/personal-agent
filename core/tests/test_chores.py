import asyncio

import chores


class FakeCore:
    def __init__(self, ready=True):
        self.ready, self.turn, self.notes, self.turns = ready, None, [], []

    def brain_ready(self):
        return (self.ready, "" if self.ready else "no key")

    async def run_turn(self, text, origin="app", **kw):
        self.turns.append((origin, text))
        return {"status": "ok", "text": "Good morning. Two reminders today."}

    async def notify(self, text, kind="notice", emergency=False):
        self.notes.append((kind, text))


def test_brief_runs_once_a_day_after_setup(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    monkeypatch.setattr(chores.brief, "due", lambda state, now=None: state.get("last") is None)
    import settings
    core = FakeCore()
    assert asyncio.run(chores.morning_brief(core)) is False          # setup not finished: nothing
    settings.save(setup_done=True)
    assert asyncio.run(chores.morning_brief(core)) is True
    assert core.turns[0][0] == "routine" and core.notes == [("brief", "Good morning. Two reminders today.")]
    assert asyncio.run(chores.morning_brief(core)) is False          # once a day


def test_no_brain_no_brief(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    monkeypatch.setattr(chores.brief, "due", lambda state, now=None: True)
    import settings
    settings.save(setup_done=True)
    core = FakeCore(ready=False)
    assert asyncio.run(chores.morning_brief(core)) is False and not core.turns
