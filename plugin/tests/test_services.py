"""Run-out alerts: the user's own list of paid services in state/services.json, a daily check, a monthly report.
Nothing is on the list until the user adds it, and nothing here fetches anything in tests (the fetcher is injected)."""
import datetime as dt
import json
import os
import stat

import pytest

from personal_agent import life_settings, services

TODAY = dt.date(2031, 3, 17)
NOW = dt.datetime(2031, 3, 17, 10, 0)
SEARCH_URL = "https://api.example.com/v1/account"
CREDITS_URL = "https://credits.example.com/api/credits"


@pytest.fixture
def home(tmp_path):
    return tmp_path / "app-support"


def _file(home):
    return json.loads((home / "state" / "services.json").read_text())


# ---- the list ------------------------------------------------------------------------------------------------------
def test_the_list_starts_empty_and_nothing_is_seeded(home):
    assert services.load() == []
    assert services.main([]) == 0
    assert not (home / "state" / "services.json").exists()


def test_add_edit_and_remove_round_trip(home):
    services.add("Music", cost=11, currency="USD", cycle="monthly", renews="2031-04-01", today=TODAY)
    got = services.find(services.load(), "music")
    assert got["cost"] == 11 and got["currency"] == "USD" and got["added"] == "2031-03-17"
    services.edit("music", warn_days=5)
    assert services.find(services.load(), "Music")["warn_days"] == 5
    with pytest.raises(ValueError):
        services.add("Music", today=TODAY)
    with pytest.raises(ValueError):
        services.edit("Nope", cost=1)
    with pytest.raises(ValueError):
        services.add("Bad", cycle="weekly", today=TODAY)
    with pytest.raises(ValueError):
        services.add("Bad", read="api:anything", today=TODAY)
    with pytest.raises(ValueError):
        services.add("Bad", read="url", balance_url="file:///etc/passwd", today=TODAY)
    services.remove("Music")
    assert services.find(services.load(), "Music") is None


def test_the_file_is_private(home):
    services.add("Music", cost=11, currency="USD", today=TODAY)
    mode = stat.S_IMODE(os.stat(home / "state" / "services.json").st_mode)
    assert mode == 0o600


def test_used_and_a_balance_drop_both_mark_it_used(home):
    services.add("Search API", cycle="credits", read="manual", today=TODAY)
    services.mark_used("search api", "2031-03-10")
    assert services.find(services.load(), "Search API")["last_used"] == "2031-03-10"
    services.set_balance("Search API", 2000, "2031-03-15")
    services.set_balance("Search API", 1950, "2031-03-16")
    got = services.find(services.load(), "Search API")
    assert got["balance"] == 1950 and got["balance_at"] == "2031-03-16" and got["last_used"] == "2031-03-16"
    services.set_balance("Search API", 5000, "2031-03-17")             # a top-up is not use
    assert services.find(services.load(), "Search API")["last_used"] == "2031-03-16"


# ---- reading a balance from a URL -----------------------------------------------------------------------------------
@pytest.mark.parametrize("data,path,want", [
    ({"balance": 480}, "balance", 480.0),
    ({"data": {"total_credits": 10, "total_usage": 7.5}}, "data.total_credits - data.total_usage", 2.5),
    ({"items": [{"left": "12.25"}]}, "items.0.left", 12.25),
    (42, "", 42.0),
])
def test_a_balance_path_names_the_number(data, path, want):
    assert services.number_at(data, path) == want


@pytest.mark.parametrize("data,path", [({"balance": None}, "balance"), ({"a": 1}, "b"), ({"items": []}, "items.0")])
def test_a_path_with_no_number_is_an_error(data, path):
    with pytest.raises((KeyError, TypeError, ValueError)):
        services.number_at(data, path)


def test_only_the_users_own_headers_go_to_the_balance_url(home):
    services.add("Search API", cycle="credits", read="url", balance_url=SEARCH_URL, balance_path="balance",
                 unit="searches", today=TODAY)
    data = _file(home)
    data["services"][0]["balance_headers"] = {"X-Api-Key": "example-key-123"}
    (home / "state" / "services.json").write_text(json.dumps(data))
    seen = []

    def get(url, headers=None, timeout=15):
        seen.append((url, dict(headers or {})))
        return 200, {"balance": 900}
    assert services.read_balances(services.load(), get) == {"Search API": (900.0, "")}
    assert seen == [(SEARCH_URL, {"X-Api-Key": "example-key-123"})]
    assert "example-key-123" not in services.describe(services.load()[0])


def test_manual_services_are_never_fetched(home):
    services.add("Phone plan", cycle="credits", read="manual", balance_url=SEARCH_URL, today=TODAY)
    assert services.read_balances(services.load(), lambda *a, **k: pytest.fail("fetched")) == {}


# ---- the CLI -------------------------------------------------------------------------------------------------------
def test_the_cli_lists_adds_edits_and_marks_used(home, capsys):
    assert services.main(["add", "Music", "--cost", "11", "USD", "--cycle", "monthly", "--renews",
                          "2031-04-01"]) == 0
    assert services.main(["edit", "Music", "--warn-below", "3", "--keep", "yes"]) == 0
    assert services.main(["used", "Music"]) == 0
    assert services.main(["balance", "Music", "12.5"]) == 0
    assert services.main(["add", "Search API", "--cycle", "credits", "--read", "url", "--balance-url", SEARCH_URL,
                          "--balance-path", "balance", "--unit", "searches"]) == 0
    capsys.readouterr()
    assert services.main([]) == 0
    out = capsys.readouterr().out
    assert "Music: 11 USD monthly" in out and "renews 2031-04-01" in out
    assert "Search API: price ? credits, balance read from its URL" in out
    got = services.find(services.load(), "Music")
    assert got["warn_below"] == 3 and got["keep"] is True and got["balance"] == 12.5
    assert services.main(["remove", "Music"]) == 0
    assert services.main(["edit", "Music", "--cost", "1", "USD"]) == 1


def test_the_cli_turns_the_feature_on_and_off(home, capsys):
    assert not life_settings.enabled("runout")
    assert services.main(["on"]) == 0
    assert life_settings.enabled("runout")
    assert "Nothing is on the list yet" in capsys.readouterr().out
    assert services.main(["off"]) == 0
    assert not life_settings.enabled("runout")


def test_help_writes_nothing(home, capsys):
    assert services.main(["help"]) == 0
    assert "services add" in capsys.readouterr().out
    assert not (home / "state" / "services.json").exists()


# ---- the daily check (a fake low balance and a fake renewal each make exactly one alert, deduped daily) ------------
def _fake_get(search=None, credits=None, refuse=0):
    """(status, JSON) by URL; `search`/`credits`: a balance; `refuse`: the HTTP status the search API answers."""
    calls = []

    def get(url, headers=None, timeout=15):
        calls.append(url)
        if url == SEARCH_URL:
            return (refuse, None) if refuse else (200, {"balance": search})
        if url == CREDITS_URL:
            return 200, {"data": {"total_credits": credits, "total_usage": 0}}
        return 404, None
    get.calls = calls
    return get


def _on():
    life_settings.update("runout", on=True)
    services.add("Search API", what="web search", cycle="credits", read="url", balance_url=SEARCH_URL,
                 balance_path="balance", unit="searches", warn_below=1000, action="top up at example.com",
                 today=TODAY)
    services.add("Model credits", cycle="credits", read="url", balance_url=CREDITS_URL,
                 balance_path="data.total_credits - data.total_usage", unit="USD", warn_below=2, out_below=0.1,
                 today=TODAY)
    services.add("Hosting", cycle="monthly", today=TODAY)
    services.add("Domain", cycle="yearly", today=TODAY)


def test_nothing_is_read_or_said_while_it_is_off(home):
    get = _fake_get(search=0, credits=0)
    assert services.tick(NOW, get=get) == [] and get.calls == []
    assert not (home / "state" / "services.json").exists()


def test_a_low_balance_is_one_line_a_day(home):
    _on()
    first = services.tick(NOW, get=_fake_get(search=480, credits=5))
    assert [(a["kind"], a["emergency"]) for a in first] == [("alarm", False)]
    assert first[0]["text"] == ("⚠️ Search API is low: 480 searches left (you asked to hear under 1,000). "
                                "Next: top up at example.com.")
    assert services.tick(NOW.replace(hour=15), get=_fake_get(search=400, credits=5)) == []
    again = services.tick(NOW + dt.timedelta(days=1), get=_fake_get(search=300, credits=5))
    assert len(again) == 1 and "300 searches" in again[0]["text"]
    assert services.find(services.load(), "Search API")["balance"] == 300


def test_ran_out_is_urgent_and_says_nothing_else_for_that_service(home):
    _on()
    said = services.tick(NOW, get=_fake_get(search=0, credits=0.04))
    assert [(a["kind"], a["emergency"]) for a in said] == [("alarm", True), ("alarm", True)]
    texts = " ".join(a["text"] for a in said)
    assert "🚨 Search API ran out (0 searches left), so web search stops" in texts
    assert "🚨 Model credits ran out ($0.04 left)" in texts
    assert "is low" not in texts
    assert services.tick(NOW.replace(hour=11), get=_fake_get(search=0, credits=0.04)) == []


def test_a_renewal_is_one_line_before_its_date_and_rolls_on_after_it(home):
    _on()
    services.edit("Hosting", cost=5, currency="USD", renews="2031-03-20")
    services.edit("Domain", renews="2030-10-05")
    said = services.tick(NOW, get=_fake_get(search=5000, credits=5))
    assert [(a["kind"], a["emergency"]) for a in said] == [("note", False)]
    assert said[0]["text"].startswith("🔁 Hosting renews in 3 days (Thu 20 Mar) for 5 USD.")
    assert len(said[0]["text"]) <= 140
    for day in (1, 2, 3):
        assert services.tick(NOW + dt.timedelta(days=day), get=_fake_get(search=5000, credits=5)) == []
    assert services.find(services.load(), "Domain")["renews"] == "2031-10-05", "a passed date moves on a cycle"
    services.tick(NOW + dt.timedelta(days=4), get=_fake_get(search=5000, credits=5))
    assert services.find(services.load(), "Hosting")["renews"] == "2031-04-20"


def test_the_renewal_window_is_the_users_number(home):
    _on()
    life_settings.update("runout", warn_days=7)
    services.edit("Hosting", renews="2031-03-23")
    said = services.tick(NOW, get=_fake_get(search=5000, credits=5))
    assert len(said) == 1 and "in 6 days" in said[0]["text"]


def test_a_refused_read_is_said_once_and_again_only_a_week_later(home):
    _on()
    refused = _fake_get(refuse=401, credits=5)
    said = services.tick(NOW, get=refused)
    assert len(said) == 1 and said[0]["kind"] == "alarm" and not said[0]["emergency"]
    assert "can't read Search API's balance (HTTP 401)" in said[0]["text"]
    assert "services.json" in said[0]["text"]
    for day in range(1, 7):
        assert services.tick(NOW + dt.timedelta(days=day), get=refused) == [], day
    again = services.tick(NOW + dt.timedelta(days=7), get=refused)
    assert len(again) == 1 and "can't read Search API's balance" in again[0]["text"]


def test_no_network_says_nothing(home):
    _on()
    assert services.tick(NOW, get=lambda url, headers=None, timeout=15: (0, None)) == []


def test_check_shows_what_would_be_said_without_sending_or_deduping(home, capsys, monkeypatch):
    _on()
    monkeypatch.setattr(services, "_get", _fake_get(search=480, credits=5))
    assert services.main(["check"]) == 0 and services.main(["check"]) == 0
    assert capsys.readouterr().out.count("Search API is low") == 2


# ---- the monthly report ------------------------------------------------------------------------------------------
def _row(name, **fields):
    return dict(services._blank(name, "2031-01-01"), **fields)


@pytest.fixture
def book(home):
    services.save([
        _row("Music", cost=11, currency="USD", cycle="monthly", renews="2031-04-05", last_used="2031-03-25"),
        _row("Hosting", cost=5, currency="USD", cycle="monthly", last_used="2031-01-30"),
        _row("Domain", cost=12, currency="USD", cycle="yearly", renews="2031-04-20", keep=True),
        _row("Cloud storage", cycle="monthly", keep=True),
        _row("Search API", cycle="credits", balance=1950, unit="searches"),
        _row("Model credits", cycle="credits", balance=4.7, unit="USD"),
    ])
    return home


FIRST = dt.datetime(2031, 4, 1, 10, 0)


def test_the_monthly_report_is_due_once_on_the_first_days_of_a_month():
    assert services.monthly_due(FIRST, "2031-03")
    assert not services.monthly_due(FIRST, "2031-04")
    assert not services.monthly_due(FIRST.replace(hour=9), "2031-03"), "after the morning brief"
    assert services.monthly_due(FIRST.replace(day=3, hour=20), "2031-03"), "the app was closed on the 1st"
    assert not services.monthly_due(FIRST.replace(day=4), "2031-03"), "too late: next month's"


def test_the_monthly_report_totals_and_asks_about_the_unused(book):
    lines = services.monthly_text(FIRST).split("\n")
    assert lines[0] == "• Every month: about 17 USD for the 3 with a price"
    assert "• Renews in April: Music 5 Apr (11 USD), Domain 20 Apr (12 USD)" in lines
    assert "• Credits now: Search API 1,950 searches, Model credits $4.70" in lines
    assert "• Hosting (5 USD a month): not used in 61 days, cancel?" in lines
    assert "• No price yet: Cloud storage" in lines
    assert lines[-1] == "Next: keep or cancel Hosting"
    assert len(lines) <= 6 and all(len(line) <= 110 for line in lines)


def test_several_currencies_are_summed_apart_never_converted(home):
    services.save([_row("Music", cost=11, currency="USD", cycle="monthly"),
                   _row("Fitness club", cost=240, currency="SEK", cycle="monthly", keep=True)])
    first = services.monthly_text(FIRST).split("\n")[0]
    assert first == "• Every month: about 240 SEK + 11 USD for the 2 with a price"


def test_report_prints_it_now(book, capsys):
    assert services.main(["report"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("🧾 What I pay for\n• Every month: about 17 USD") and "Credits now: Search API" in out


def test_the_report_with_nothing_on_the_list_is_empty(home):
    services.save([])
    assert services.monthly_text(FIRST) == ""
