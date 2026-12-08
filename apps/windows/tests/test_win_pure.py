import pytest

from win import keys, motion


def test_parse_combo():
    assert keys.parse_combo("ctrl+l") == [0x11, ord("L")]
    assert keys.parse_combo("cmd+shift+t") == [0x11, 0x10, ord("T")]
    assert keys.parse_combo("enter") == [0x0D] and keys.parse_combo("f5") == [0x74]
    with pytest.raises(ValueError):
        keys.parse_combo("ctrl+banana")


def test_eased_path_ends_on_target_and_eases():
    path = motion.eased_path((0, 0), (300, 100))
    assert len(path) >= 6 and path[-1][:2] == (300, 100)
    xs = [p[0] for p in path]
    assert xs == sorted(xs)
    first_step, middle_step = xs[0], xs[len(xs) // 2] - xs[len(xs) // 2 - 1]
    assert first_step < middle_step                       # slow start, faster middle
    assert motion.MIN_MS <= sum(p[2] for p in path) <= motion.MAX_MS


def test_short_moves_still_take_a_moment():
    assert motion.duration_ms((0, 0), (1, 1)) == motion.MIN_MS
    assert motion.duration_ms((0, 0), (5000, 0)) == motion.MAX_MS


def test_input_structs_have_the_windows_x64_layout():
    import ctypes

    from win import input as win_input
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(win_input.INPUT) == 40
    event = win_input.key_event(vk=0x41)
    assert event.type == win_input.INPUT_KEYBOARD and event.ki.dwExtraInfo == win_input.TAG
    assert win_input.mouse_event(0x0002).mi.dwExtraInfo == win_input.TAG


def test_long_text_is_pasted(monkeypatch):
    from win import input as win_input
    pasted, keys_sent = [], []
    monkeypatch.setattr(win_input, "key", keys_sent.append)
    win_input.type_text("x" * 41, set_clipboard=pasted.append)
    assert pasted == ["x" * 41] and keys_sent == ["ctrl+v"]


def test_short_text_is_typed_as_unicode(monkeypatch):
    from win import input as win_input
    sent = []
    monkeypatch.setattr(win_input, "_send", lambda *events: sent.extend(events))
    win_input.type_text("hé")
    assert [e.ki.wScan for e in sent] == [ord("h"), ord("h"), ord("é"), ord("é")]
    assert sent[1].ki.dwFlags & win_input.KEYEVENTF_KEYUP


def test_navigation_keys_are_extended():
    from win import input as win_input
    ext, up = win_input.KEYEVENTF_EXTENDEDKEY, win_input.KEYEVENTF_KEYUP
    events = win_input.key_events("ctrl+shift+left")
    assert [(e.ki.wVk, e.ki.dwFlags) for e in events] == [
        (0x11, 0), (0x10, 0), (0x25, ext), (0x25, ext | up), (0x10, up), (0x11, up)]
    for name in ("up", "down", "right", "delete", "home", "end", "insert", "pageup", "pagedown", "win"):
        downs = win_input.key_events(name)
        assert all(e.ki.dwFlags & ext for e in downs), name
    assert not any(e.ki.dwFlags & ext for e in win_input.key_events("ctrl+v"))
    assert not any(e.ki.dwFlags & ext for e in win_input.key_events("enter"))


def test_paste_puts_the_users_clipboard_back():
    from win import input as win_input
    board, pressed, slept = ["their notes"], [], []

    def set_clip(text):
        board[0] = text
    win_input.paste("long text " * 5, set_clip, lambda: board[0], press=pressed.append, sleep=slept.append)
    assert pressed == ["ctrl+v"] and board[0] == "their notes" and slept == [win_input.RESTORE_AFTER_S]


def test_paste_leaves_a_new_copy_alone():
    from win import input as win_input
    board = ["their notes"]

    def press(_combo):
        board[0] = "copied meanwhile"                # the user copied something before the restore
    win_input.paste("ours", lambda t: board.__setitem__(0, t), lambda: board[0], press=press, sleep=lambda s: None)
    assert board[0] == "copied meanwhile"


def test_paste_with_empty_clipboard_does_not_wait():
    from win import input as win_input
    board, slept = [""], []
    win_input.paste("ours", lambda t: board.__setitem__(0, t), lambda: board[0], press=lambda c: None,
                    sleep=slept.append)
    assert board[0] == "ours" and slept == []


def test_screenshot_points_map_to_the_screen():
    from win import capture
    assert capture.to_screen(640, 360, 100, 50, 0.5) == (1380, 770)
    assert capture.to_screen(10, 20, -1920, 0, 1.0) == (-1910, 20)        # a monitor left of the main one
    assert capture.to_screen(10, 20, 0, 0, 0) == (10, 20)                   # no scale: 1


def test_jpeg_carries_its_scale():
    PIL = pytest.importorskip("PIL.Image")
    from win import capture
    shot = capture.to_jpeg(PIL.new("RGB", (2560, 1600)))
    assert shot["scale"] == 0.5 and (shot["w"], shot["h"]) == (1280, 800)
    assert capture.to_jpeg(PIL.new("RGB", (800, 600)))["scale"] == 1.0


def test_clipboard_open_retries_then_gives_up():
    from win import clipboard
    answers, waits = [False, False, True], []
    clipboard.open_with_retry(lambda hwnd: answers.pop(0), hwnd=7, sleep=waits.append)
    assert waits == [clipboard.OPEN_WAIT_S] * 2
    with pytest.raises(OSError):
        clipboard.open_with_retry(lambda hwnd: False, tries=3, sleep=lambda s: None)


def test_uia_worker_runs_everything_on_one_initialized_thread():
    import asyncio
    import threading

    from win import uia
    inits = []
    worker = uia.Worker(initializer=lambda: inits.append(threading.get_ident()) or "com")

    async def main():
        idents = await asyncio.gather(*[worker.run(threading.get_ident) for _ in range(8)])
        return set(idents), await worker.run(lambda a, b=0: a + b, 2, b=3)
    try:
        idents, total = asyncio.run(main())
    finally:
        worker.shutdown()
    assert len(idents) == 1 and inits == list(idents) and total == 5 and worker._keep == "com"
