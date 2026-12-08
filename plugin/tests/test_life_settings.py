"""Life settings: every feature is opt-in, and the file never breaks a turn."""
import os

import pytest

from personal_agent import life_settings


@pytest.fixture
def home():
    return os.environ["PA_APP_SUPPORT"]


def test_every_feature_is_off_until_the_user_turns_it_on():
    assert not any(life_settings.enabled(f) for f in life_settings.FEATURES)


def test_update_turns_a_feature_on_and_keeps_its_numbers():
    life_settings.update("sleep", on=True, bedtime="23:00")
    assert life_settings.enabled("sleep")
    assert life_settings.get("sleep", "bedtime") == "23:00"
    assert life_settings.get("sleep", "wake", "07:30") == "07:30"
    life_settings.update("sleep", bedtime="22:30")
    assert life_settings.get("sleep", "bedtime") == "22:30" and life_settings.enabled("sleep")


def test_a_broken_file_reads_as_everything_off(home):
    os.makedirs(os.path.join(home, "state"), exist_ok=True)
    with open(os.path.join(home, "state", "life.json"), "w") as handle:
        handle.write("{not json")
    assert life_settings.load() == {} and not life_settings.enabled("runout")


def test_an_unknown_feature_is_refused():
    with pytest.raises(ValueError):
        life_settings.update("people", on=True)
