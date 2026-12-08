"""Mouse paths that are easy to follow: eased, short, ending exactly on the target.

The pointer glides instead of jumping, so the user can see where the agent is going, and apps that react to hover
and movement behave as they do for a person.
"""
from __future__ import annotations

import math

MIN_MS, MAX_MS, STEP_MS = 60, 250, 16


def duration_ms(start, end) -> int:
    distance = math.hypot(end[0] - start[0], end[1] - start[1])
    return int(max(MIN_MS, min(MAX_MS, 60 + distance * 0.25)))


def eased_path(start, end, ms: int | None = None) -> list[tuple[int, int, int]]:
    """[(x, y, delay_ms)] from start to end; ease-in-out; at least 6 points; the last point is the target."""
    ms = int(max(MIN_MS, min(MAX_MS, ms if ms is not None else duration_ms(start, end))))
    steps = max(6, ms // STEP_MS)
    out = []
    for i in range(1, steps + 1):
        t = i / steps
        e = t * t * (3 - 2 * t)
        out.append((round(start[0] + (end[0] - start[0]) * e), round(start[1] + (end[1] - start[1]) * e),
                    ms // steps))
    out[-1] = (int(end[0]), int(end[1]), out[-1][2])
    return out
