"""The wake-word decision, separated from the audio plumbing.

``wake.py`` owns the microphone, the audio stream and the model. Everything
that decides *"did the user just say the wake word?"* lives here instead, as a
small state machine, so it can be tested frame by frame without a room and a
voice.

Two properties matter more than cleverness:

- **A wake must be confirmed, not glimpsed.** A single loud frame above the
  threshold is noise; N consecutive ones are the word.
- **Noise raises the bar, it never silences it.** The floor adapts upward so a
  noisy room does not cause false wakes, but it is capped, so a sustained loud
  sound cannot raise the gate above ordinary speech and leave the assistant
  permanently deaf.
"""

from __future__ import annotations

import collections
import statistics
import time
from typing import Deque, List, Optional, Tuple

MIN_FLOOR_RMS = 150.0
FLOOR_FACTOR = 2.0
MIN_GATE_RMS = 400.0
MAX_GATE_RMS = 8000.0
FLOOR_WINDOW_SECONDS = 600
FLOOR_REFRESH_SECONDS = 10.0


class WakeGate:
    def __init__(self, *, threshold: float, confirm_frames: int, cooldown_s: float,
                 rate: int, chunk: int, now: Optional[float] = None,
                 min_floor: float = MIN_FLOOR_RMS, max_gate: float = MAX_GATE_RMS):
        self.threshold = float(threshold)
        self.confirm_frames = max(1, int(confirm_frames))
        self.cooldown_s = float(cooldown_s)
        self.min_floor = float(min_floor)
        self.max_gate = float(max_gate)
        self.rate = int(rate)
        self.chunk = int(chunk)
        window = max(1, int(FLOOR_WINDOW_SECONDS * self.rate / max(1, self.chunk)))
        self._noise: Deque[float] = collections.deque(maxlen=window)
        self._floor = self.min_floor
        self._floor_at = now if now is not None else time.time()
        self._confirm = 0
        self._last_trigger = 0.0
        self._ring: Deque[bytes] = collections.deque(
            maxlen=max(1, int(self.rate * 5 / max(1, self.chunk))))
        self.paused = False

    # -- introspection --------------------------------------------------
    @property
    def floor_rms(self) -> float:
        return self._floor

    @property
    def gate_rms(self) -> float:
        return min(self.max_gate, max(self._floor * FLOOR_FACTOR, MIN_GATE_RMS))

    @property
    def confirm_count(self) -> int:
        return self._confirm

    def clip(self) -> List[bytes]:
        return list(self._ring)

    # -- state ----------------------------------------------------------
    def set_paused(self, paused: bool) -> None:
        self.paused = bool(paused)
        if self.paused:
            self._confirm = 0
            self._ring.clear()

    def observe_noise(self, rms: float) -> None:
        """Record a frame as ambient noise.

        Only frames the gate rejected are treated as noise. Taking the floor
        from *all* audio would let continuous speech raise the floor to speech
        level and the gate to twice that, so the wake word could never fire in
        a room where someone was talking.
        """
        self._noise.append(float(rms))

    def refresh_floor(self, now: Optional[float] = None) -> float:
        now = time.time() if now is None else float(now)
        # A backwards clock (NTP correction, sleep) must not freeze the
        # floor indefinitely: treat "earlier than we last looked" as due.
        if 0 <= now - self._floor_at < FLOOR_REFRESH_SECONDS:
            return self._floor
        self._floor_at = now
        if not self._noise:
            return self._floor
        try:
            ordered = sorted(self._noise)
            median = float(statistics.median(ordered))
        except statistics.StatisticsError:
            return self._floor
        target = max(self.min_floor, median)
        if target < self._floor:
            self._floor = target
        else:
            self._floor = min(self._floor + (target - self._floor) * 0.5, target)
        return self._floor

    # -- the decision ---------------------------------------------------
    def feed(self, frame: bytes, rms: float, prediction: Optional[dict] = None, *,
             now: Optional[float] = None, scored: bool = True) -> Tuple[bool, str]:
        """Feed one frame. Returns ``(triggered, reason)``."""
        now = time.time() if now is None else float(now)
        if self.paused:
            self._confirm = 0
            self._ring.clear()
            return False, "paused"
        self._ring.append(bytes(frame))
        self.refresh_floor(now)
        if rms < self.gate_rms:
            self.observe_noise(rms)
            self._confirm = 0
            return False, "below_gate"
        if not scored:
            self._confirm = 0
            return False, "unscored"
        if not prediction:
            self._confirm = 0
            return False, "no_prediction"
        best = max((float(value) for value in prediction.values()), default=0.0)
        if best < self.threshold:
            self._confirm = 0
            return False, "below_threshold"
        self._confirm += 1
        if self._confirm < self.confirm_frames:
            return False, "confirming"
        self._confirm = 0
        # Only enforce the cooldown when time actually moved forward, so a
        # backwards clock cannot wedge the wake word off permanently.
        if self._last_trigger and 0 <= now - self._last_trigger < self.cooldown_s:
            return False, "cooldown"
        self._last_trigger = now
        return True, "wake"

    def simulate(self, rms: float, score: float, frames: int = 1, *,
                 now: Optional[float] = None, scored: bool = True) -> List[Tuple[bool, str]]:
        """Feed ``frames`` identical frames with a given loudness and score (for tests and tuning)."""
        step = self.chunk / float(self.rate or 1)
        base = time.time() if now is None else float(now)
        out: List[Tuple[bool, str]] = []
        for index in range(max(0, int(frames))):
            prediction = {"wake": float(score)} if scored else None
            out.append(self.feed(b"\x00\x00" * (self.chunk // 2), rms, prediction,
                                 now=base + index * step, scored=scored))
        return out
