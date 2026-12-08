import json

import pytest

from win import capture, presence, uia


def test_flatten_keeps_what_matters():
    nodes = [{"name": "OK", "role": "ButtonControl", "rect": (10, 10, 50, 30)},
             {"name": "", "role": "PaneControl", "rect": (0, 0, 800, 600)},
             {"name": "", "role": "EditControl", "rect": (0, 40, 200, 60)},
             {"name": "Hidden", "role": "ButtonControl", "rect": (0, 0, 10, 10), "offscreen": True},
             {"name": "Zero", "role": "TextControl", "rect": (5, 5, 5, 5)},
             {"name": "Title", "role": "TextControl", "rect": (0, 0, 100, 20), "enabled": False}]
    out = uia.flatten(nodes)
    assert [(e["id"], e["name"], e["role"]) for e in out] == [(0, "OK", "Button"), (1, "", "Edit"), (2, "Title", "Text")]
    assert out[0]["rect"] == [10, 10, 40, 20] and uia.center(out[0]) == (30, 20) and out[2]["enabled"] is False
    assert len(uia.flatten(nodes * 100, max_elements=5)) == 5


def test_fit_and_jpeg():
    assert capture.fit(2560, 1440) == (1280, 720) and capture.fit(800, 600) == (800, 600)
    PIL = pytest.importorskip("PIL.Image")
    shot = capture.to_jpeg(PIL.new("RGB", (2000, 1000), (40, 90, 120)))
    assert (shot["w"], shot["h"]) == (1280, 640) and shot["bytes"] > 0


def test_presence_pauses_on_human_input_and_resumes():
    now = [0.0]
    p = presence.Presence(clock=lambda: now[0], idle_resume_s=120)
    p.allow()
    p.human_input()
    with pytest.raises(PermissionError):
        p.allow()
    now[0] = 60
    assert p.is_paused()
    now[0] = 121
    assert not p.is_paused()
    p.human_input()
    p.resume()
    p.allow()
