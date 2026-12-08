import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from wake_gate import (
    FLOOR_FACTOR,
    MAX_GATE_RMS,
    MIN_GATE_RMS,
    MIN_FLOOR_RMS,
    WakeGate,
)


def gate(**over):
    params = {
        "threshold": 0.4,
        "confirm_frames": 3,
        "cooldown_s": 4.0,
        "rate": 16000,
        "chunk": 1280,
        "now": 1000.0,
    }
    params.update(over)
    return WakeGate(**params)


def loud(score=0.9, rms=3000.0):
    return WakeGate.simulate(gate(), rms=rms, score=score, frames=1)


def test_quiet_audio_never_triggers():
    g = gate()
    results = g.simulate(rms=50.0, score=0.99, frames=10)
    assert not any(triggered for triggered, _ in results)
    assert results[-1][1] == "below_gate"


def test_a_single_loud_frame_is_not_a_wake():
    g = gate()
    triggered, reason = g.simulate(rms=3000.0, score=0.95, frames=1)[0]
    assert triggered is False
    assert reason == "confirming"
    assert g.confirm_count == 1


def test_consecutive_frames_confirm_a_wake():
    g = gate()
    results = g.simulate(rms=3000.0, score=0.95, frames=3)
    assert results[-1] == (True, "wake")
    assert g.confirm_count == 0, "counter resets after firing"


def test_a_dropped_frame_resets_the_confirmation():
    g = gate()
    g.simulate(rms=3000.0, score=0.95, frames=2)
    assert g.confirm_count == 2
    g.feed(b"\x00\x00" * 640, 3000.0, {"wake": 0.1}, now=1000.2)
    assert g.confirm_count == 0


def test_a_loud_frame_below_the_threshold_resets_the_confirmation():
    g = gate()
    g.simulate(rms=3000.0, score=0.95, frames=2)
    g.feed(b"\x00\x00" * 640, 3000.0, {"wake": 0.2}, now=1000.2)
    assert g.confirm_count == 0


def test_quiet_frames_between_loud_ones_do_not_confirm():
    g = gate()
    for index in range(6):
        g.feed(b"\x00\x00" * 640, 60.0, {"wake": 0.99}, now=1000.0 + index * 0.08)
    assert g.confirm_count == 0


def test_cooldown_suppresses_an_immediate_second_wake():
    g = gate()
    g.simulate(rms=3000.0, score=0.95, frames=3, now=1000.0)
    again = g.simulate(rms=3000.0, score=0.95, frames=3, now=1000.5)
    assert not any(triggered for triggered, _ in again)
    assert again[-1][1] == "cooldown"


def test_a_wake_after_the_cooldown_fires_again():
    g = gate()
    g.simulate(rms=3000.0, score=0.95, frames=3, now=1000.0)
    later = g.simulate(rms=3000.0, score=0.95, frames=3, now=1010.0)
    assert later[-1] == (True, "wake")


def test_pausing_drops_history_and_confirmation():
    g = gate()
    g.simulate(rms=3000.0, score=0.95, frames=2)
    assert g.confirm_count == 2
    g.set_paused(True)
    assert g.confirm_count == 0
    assert g.clip() == []
    triggered, reason = g.feed(b"\x00\x00" * 640, 3000.0, {"wake": 0.99}, now=1001.0)
    assert triggered is False
    assert reason == "paused"


def test_unscored_frames_never_confirm():
    g = gate()
    results = g.simulate(rms=3000.0, score=0.0, frames=5, scored=False)
    assert not any(triggered for triggered, _ in results)
    assert results[-1][1] == "unscored"


def test_a_missing_prediction_is_not_a_wake():
    g = gate()
    triggered, reason = g.feed(b"\x00\x00" * 640, 3000.0, None, now=1000.0)
    assert triggered is False
    assert reason == "no_prediction"


def test_the_gate_never_falls_below_the_absolute_floor():
    g = gate()
    assert g.gate_rms >= MIN_GATE_RMS


def _settle_noise(g, rms, seconds=12.0, start=1000.0, step=0.08):
    """Feed quiet ambient noise long enough for the floor to adapt."""
    count = max(1, int(seconds / step))
    for index in range(count):
        g.feed(b"\x00\x00" * 640, rms, None, now=start + index * step)
        g.refresh_floor(now=start + index * step + 11)


def test_a_noisy_room_raises_the_bar_without_silencing_it():
    g = gate()
    assert g.gate_rms == pytest.approx(MIN_GATE_RMS)
    _settle_noise(g, 200.0, start=1000.0)
    assert g.floor_rms > MIN_FLOOR_RMS
    _settle_noise(g, 300.0, start=2000.0)
    assert g.gate_rms > MIN_GATE_RMS, "ambient noise should raise the bar"
    assert g.gate_rms <= MAX_GATE_RMS, "the gate must stay inside ordinary speech range"


def test_a_noisy_room_still_allows_a_normal_voice():
    g = gate()
    _settle_noise(g, 300.0, start=1000.0)
    woke = g.simulate(rms=2500.0, score=0.95, frames=3, now=3000.0)
    assert woke[-1] == (True, "wake"), "a raised gate must not deafen ordinary speech"


def test_sustained_loud_noise_cannot_raise_the_gate_without_limit():
    g = gate()
    _settle_noise(g, 600.0, seconds=60.0, start=1000.0)
    assert g.gate_rms <= MAX_GATE_RMS
    for _ in range(200):
        g.feed(b"\x00\x00" * 640, 30000.0, {"wake": 0.99}, now=5000.0 + _ * 0.08)
    g.refresh_floor(now=6000.0)
    assert g.gate_rms <= MAX_GATE_RMS, "loud speech must not raise the floor"


def test_the_floor_follows_the_room_back_down():
    g = gate()
    _settle_noise(g, 300.0, start=1000.0)
    loud_floor = g.floor_rms
    assert loud_floor > MIN_FLOOR_RMS
    _settle_noise(g, 40.0, start=3000.0)
    assert g.floor_rms < loud_floor
    assert g.floor_rms >= MIN_FLOOR_RMS


def test_a_backwards_clock_does_not_freeze_the_floor():
    g = gate()
    _settle_noise(g, 300.0, start=5000.0)
    high = g.floor_rms
    assert high > MIN_FLOOR_RMS
    g.refresh_floor(now=4000.0)
    _settle_noise(g, 40.0, start=4000.0)
    g.refresh_floor(now=6000.0)
    assert g.floor_rms < high, "a backwards clock must not freeze adaptation"


def test_a_backwards_clock_does_not_wedge_the_wake_word():
    g = gate()
    g.simulate(rms=3000.0, score=0.95, frames=3, now=9000.0)
    later = g.simulate(rms=3000.0, score=0.95, frames=3, now=1000.0)
    assert later[-1] == (True, "wake")


def test_the_ring_buffer_keeps_recent_audio_for_the_trigger_clip():
    g = gate(chunk=1280, rate=16000)
    frame = b"\x01\x02" * 640
    for _ in range(3):
        g.feed(frame, 3000.0, {"wake": 0.1}, now=1000.0)
    clip = g.clip()
    assert clip and all(item == frame for item in clip)
    assert len(clip) <= int(16000 * 5 / 1280)


def test_the_wake_works_at_the_documented_defaults():
    g = gate()
    assert g.threshold == 0.4
    assert g.confirm_frames == 3
    results = g.simulate(rms=2000.0, score=0.5, frames=3, now=1000.0)
    assert results[-1] == (True, "wake")


def test_speech_alone_never_silences_the_wake_word():
    g = gate()
    for _ in range(300):
        g.feed(b"\x00\x00" * 640, 2200.0, {"wake": 0.95}, now=1000.0 + _ * 0.08)
    g.refresh_floor(now=2000.0)
    assert g.gate_rms <= MIN_GATE_RMS * 2
    woke = g.simulate(rms=2200.0, score=0.95, frames=3, now=3000.0)
    assert woke[-1] == (True, "wake")
