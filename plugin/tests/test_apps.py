"""Apps by API: the agent looks and drafts on its own; anything that goes out is refused."""
import pytest

from personal_agent import apps


@pytest.mark.parametrize("slug", ["GMAIL_FETCH_EMAILS", "GOOGLECALENDAR_EVENTS_LIST", "STRIPE_LIST_CHARGES",
                                  "GITHUB_GET_A_REPOSITORY", "GMAIL_CREATE_EMAIL_DRAFT", "NOTION_SEARCH_NOTION_PAGE",
                                  "POSTHOG_RETRIEVE_INSIGHTS"])
def test_looking_and_drafting_run(slug):
    assert apps.allowed(slug)[0], slug


@pytest.mark.parametrize("slug", ["GMAIL_SEND_EMAIL", "GMAIL_SEND_DRAFT", "GMAIL_REPLY_TO_THREAD", "STRIPE_CREATE_REFUND",
                                  "GOOGLECALENDAR_CREATE_EVENT", "GITHUB_MERGE_A_PULL_REQUEST", "SLACK_CHAT_POST_MESSAGE",
                                  "TWITTER_CREATION_OF_A_POST", "GMAIL_DELETE_DRAFT", "NOTION_UPDATE_PAGE", "SOMETHING_ODD", ""])
def test_anything_that_goes_out_or_is_unclear_is_refused(slug):
    assert not apps.allowed(slug)[0], slug


def test_run_refuses_before_touching_composio(monkeypatch):
    monkeypatch.setattr(apps, "_cli", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(PermissionError):
        apps.run("GMAIL_SEND_EMAIL", "{}")


def test_not_logged_in_says_how_to_fix_it(monkeypatch):
    monkeypatch.setattr(apps, "logged_in", lambda: False)
    assert "composio login" in apps.run("GMAIL_FETCH_EMAILS")


def test_login_is_only_checked_never_read(tmp_path, monkeypatch):
    login = tmp_path / "user_data.json"
    monkeypatch.setattr(apps, "LOGIN_FILE", str(login))
    assert not apps.logged_in()
    login.write_text("{}")
    assert apps.logged_in()
