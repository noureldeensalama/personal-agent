from personal_agent import secrets_check


def test_keys_and_labelled_passwords_are_hidden():
    text = ("Your key is sk-or-v1-abcdefghijklmnop0123 and the token: ghp_abcdefghijklmnopqrstu. "  # gitleaks:allow
            "password = hunter2hunter2")
    out = secrets_check.redact(text)
    assert "sk-or" not in out and "ghp_" not in out and "hunter2" not in out
    assert out.count("[hidden]") == 3 and out.startswith("Your key is [hidden]")


def test_ordinary_text_is_untouched():
    text = "I renamed marketing-plan-2026-10-17.md and the password manager is open."
    assert secrets_check.redact(text) == text
