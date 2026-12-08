"""Where a spoken update goes: the speakers when the user is at the Mac, the phone when they are away."""
import updates


def test_at_the_mac_means_unlocked_and_recently_active():
    assert updates.at_mac(locked=False, idle=30)
    assert not updates.at_mac(locked=False, idle=900)
    assert not updates.at_mac(locked=True, idle=1)


def test_quiet_hours_hold_back_voice_notes_at_night():
    assert updates.voice_note_hours(12) and updates.voice_note_hours(8) and updates.voice_note_hours(22)
    assert not updates.voice_note_hours(23) and not updates.voice_note_hours(3)


def test_chimes_pick_the_moment_and_stay_quiet_when_away_or_at_night(monkeypatch):
    played = []
    monkeypatch.setenv("PA_CHIMES", "1")
    monkeypatch.setattr(updates.subprocess, "Popen", lambda cmd, **kw: played.append(cmd[-1]))
    monkeypatch.setattr(updates, "voice_note_hours", lambda hour=None: True)
    assert updates.chime_for("All done.\n\n✔️ Checked independently: all 3 milestones held up.") == "win"
    assert updates.chime_for("Done: add dark mode") == "done"
    assert updates.chime_for("Step 2 of 5 done: Sort the downloads folder.") == "step"
    assert updates.chime_for("❌ The build failed for x") == "fail"
    assert updates.chime_for("Plan for: x") == ""
    assert updates.chime("win", at=True) and played[-1].endswith("Hero.aiff")
    assert not updates.chime("win", at=False), "not at the Mac: no sound"
    monkeypatch.setattr(updates, "voice_note_hours", lambda hour=None: False)
    assert not updates.chime("win", at=True), "quiet hours"
    monkeypatch.setenv("PA_CHIMES", "0")
    monkeypatch.setattr(updates, "voice_note_hours", lambda hour=None: True)
    assert not updates.chime("win", at=True)
