"""Whisper's prompt is built from the user's vocabulary and the agent's memory: project names and rivals in,
mis-hearings and plain English out. The built-in vocabulary is empty."""
import json
import os

import pytest

import stt_server
import stt_vocab

WORDS = {"the", "is", "live", "with", "tiny", "marketing", "food", "play", "paused", "home", "app", "projects",
         "dead", "car", "log", "pay", "tab", "store", "raised", "launched", "other", "rivals", "weekly", "numbers",
         "replies", "volumes", "dev", "drive", "this", "assistant", "status", "competitors", "people"}


def _file(root, name, title, aliases, body, folder="projects"):
    path = os.path.join(root, folder)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, name), "w", encoding="utf-8") as handle:
        handle.write(f"---\ntitle: {title}\naliases: {aliases}\n---\n\n{body}\n")


def _memory(root):
    _file(root, "zentrix.md", "Zentrix", "zentrix, zentrik",
          "## Status\n- Paused home food marketplace; Paymob fees per payment\n"
          "- Code in `/srv/code/zentrix`\n"
          "## Competitors\n- Tablya is live with a tiny marketing footprint\n"
          "- Tablya weekly numbers on Play\n"
          "- Other rivals: Quorbel, Brindle Food raised money\n")
    _file(root, "acme.md", "AcmeCorp AI", "acmecorp, acme corp, acmecorp ai, zorp",
          "## Status\n- AcmeCorp Replies: 5/5 DMs sent, USD 0 spent\n")
    _file(root, "car-log.md", "Car Log AI", "car log, carlog, car log ai", "## Status\n- Live on Play\n",
          folder="businesses")
    _file(root, "archive.md", "Paused and dead projects", "shipcheck, le ptit bistrot, velorant",
          "- Velorant AI is dead\n")


def _names(prompt):
    return [n.strip() for n in prompt.rstrip(".").split(",") if n.strip()]


def test_the_built_in_vocabulary_is_empty():
    assert stt_vocab.HEAD == ()


def test_project_names_are_in_and_the_mishearings_are_not(tmp_path):
    _memory(str(tmp_path))
    prompt = stt_vocab.build(root=str(tmp_path), words=WORDS, vocab=str(tmp_path / "none.json"))
    names = _names(prompt)
    for name in ("Zentrix", "AcmeCorp AI", "Zorp", "Car Log AI", "Tablya", "Paymob", "Brindle", "Quorbel",
                 "Shipcheck", "Velorant"):
        assert name in names, (name, prompt)
    for wrong in ("Zentrik", "Acme Corp", "Carlog", "Car Log", "Le Ptit Bistrot"):
        assert wrong not in names, (wrong, prompt)
    for noise in ("Projects", "DMs", "USD", "Paused", "Food", "Play"):
        assert noise not in names, (noise, prompt)
    assert all(ord(ch) < 128 for ch in prompt)


def test_the_users_own_words_come_first(tmp_path):
    _memory(str(tmp_path))
    vocab = tmp_path / "stt-vocab.json"
    vocab.write_text(json.dumps({"words": ["Kestrel", "Borealis Labs"]}), encoding="utf-8")
    names = _names(stt_vocab.build(root=str(tmp_path), words=WORDS, vocab=str(vocab)))
    assert names[:2] == ["Kestrel", "Borealis Labs"]


def test_people_come_before_rivals(tmp_path):
    _memory(str(tmp_path))
    with open(os.path.join(str(tmp_path), "people.md"), "w", encoding="utf-8") as handle:
        handle.write("---\ntitle: People\n---\n\n## People\n- Yusrah Okonkwo is the Zentrix partner\n")
    os.makedirs(os.path.join(str(tmp_path), "people"))
    with open(os.path.join(str(tmp_path), "people", "INDEX.md"), "w", encoding="utf-8") as handle:
        handle.write("- Zoltanka: the designer\n")
    names = _names(stt_vocab.build(root=str(tmp_path), words=WORDS, vocab=str(tmp_path / "none.json")))
    for person in ("Yusrah Okonkwo", "Zoltanka"):
        assert person in names, (person, names)
        assert names.index(person) < names.index("Tablya")
    assert names.index("Car Log AI") < names.index("Tablya") < names.index("Shipcheck")


def test_rivals_only_get_the_room_that_is_left(tmp_path):
    _memory(str(tmp_path))
    rivals = "".join(f"- Rival{chr(65 + i)}{chr(97 + i)}xo is growing\n" for i in range(26))
    _file(str(tmp_path), "big.md", "Bigco", "bigco", "## Competitors\n" + rivals)   # each named once; Tablya twice
    prompt = stt_vocab.build(root=str(tmp_path), words=WORDS, vocab=str(tmp_path / "none.json"))
    assert len(prompt) <= stt_vocab.MAX_CHARS
    assert "Bigco" in prompt and "Tablya" in prompt and "RivalZzxo" not in prompt


def test_no_memory_and_no_vocabulary_gives_no_prompt(tmp_path):
    assert stt_vocab.build(root=str(tmp_path / "missing"), words=WORDS, vocab=str(tmp_path / "none.json")) == ""


def test_a_broken_vocabulary_file_is_ignored(tmp_path):
    vocab = tmp_path / "stt-vocab.json"
    vocab.write_text("{not json", encoding="utf-8")
    assert stt_vocab.user_vocab(str(vocab)) == ([], [])


def test_the_server_starts_with_the_names_and_timestamps(monkeypatch):
    monkeypatch.setattr(stt_server, "binary", lambda: "/bin/whisper-server")
    monkeypatch.setattr(stt_server, "vocabulary", lambda: "Zentrix, Tablya.")
    cmd = stt_server.command("/m/ggml-small-q5_1.bin")
    assert "-nt" not in cmd and "--no-timestamps" not in cmd
    assert cmd[cmd.index("--prompt") + 1] == "Zentrix, Tablya."
    assert cmd[:3] == ["/bin/whisper-server", "-m", "/m/ggml-small-q5_1.bin"] and "-nf" not in cmd
    assert cmd[cmd.index("--port") + 1] == str(stt_server.PORT) and cmd[cmd.index("--host") + 1] == "127.0.0.1"
    monkeypatch.setattr(stt_server, "vocabulary", lambda: "")
    assert "--prompt" not in stt_server.command("/m/ggml-small-q5_1.bin")


def test_a_broken_memory_never_stops_the_server(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk gone")
    monkeypatch.setattr(stt_vocab, "build", boom)
    assert stt_server.vocabulary() == ""


@pytest.fixture
def fixes(tmp_path):
    path = tmp_path / "stt-vocab.json"
    path.write_text(json.dumps({"fixes": {"jeff books": "drafts box", "zen tricks": "Zentrix",
                                          "back\\slash": "x\\1y"}}), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("heard,meant", [
    ("Yeah, put it in the Jeff books please.", "Yeah, put it in the drafts box please."),
    ("check zen tricks signups", "check Zentrix signups"),
    ("the zen trickster", "the zen trickster"),                  # whole phrases only
    ("nothing to fix here", "nothing to fix here"),
])
def test_fix_heard_uses_the_users_fixes(heard, meant, fixes):
    assert stt_vocab.fix_heard(heard, vocab=fixes) == meant


def test_a_fix_is_text_never_a_pattern(fixes):
    assert stt_vocab.fix_heard("a back\\slash here", vocab=fixes) == "a x\\1y here"


def test_no_fixes_by_default(tmp_path):
    assert stt_vocab.fix_heard_log("put it in the jeff books", vocab=str(tmp_path / "none.json")) == \
        ("put it in the jeff books", [])


def test_each_fix_is_reported_for_the_log(fixes):
    fixed, found = stt_vocab.fix_heard_log("Put it in the Jeff books, then zen tricks.", vocab=fixes)
    assert fixed == "Put it in the drafts box, then Zentrix."
    assert found == [("Jeff books", "drafts box"), ("zen tricks", "Zentrix")]
