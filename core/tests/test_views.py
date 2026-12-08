"""Big views answer to a few words, locally: "close it", "show it again", "اقفلها"."""
import views


def test_whole_utterances_control_the_view():
    cases = {
        "close it": "close", "Close the dashboard.": "close", "hide that": "close", "dismiss": "close",
        "show it again": "open", "bring it back": "open", "open the dashboard again": "open",
        "next": "next", "next one please": "next", "show me the next view": "next",
        "previous one": "prev", "the last view": "prev", "go back to the previous dashboard": "prev",
        "اقفلها": "close", "اقفل الشاشة": "close", "خبيها": "close", "افتحها تاني": "open", "رجعها": "open",
        "اللي بعدها": "next", "اللي قبلها": "prev",
    }
    for said, action in cases.items():
        got = views.command(said)
        assert got and got[0] == action, (said, got)


def test_replies_match_the_language():
    assert views.command("close it") == ("close", "Closed.")
    assert views.command("اقفلها") == ("close", "تمام.")


def test_real_requests_still_go_to_the_model():
    for said in ("close the browser tab", "show me signups again for last week", "open the browser",
                 "next week's plan", "close my 3pm meeting", "what's the last thing I said",
                 "hide my email from the screen share", "", None):
        assert views.command(said) is None, said


def test_frame():
    assert views.frame("close") == {"role": "canvas", "data": {"action": "close"}}
