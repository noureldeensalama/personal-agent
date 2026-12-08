"""msg_cards: every phone message kept as a card for the app, newest MAX_CARDS."""
import json
import re
import threading

import msg_cards


def card(folder, n=0, **more):
    shaped = {"headline": f"Headline {n}", "detail": f"Detail {n}", "body": f"Headline {n}\nbody {n}",
              "buttons": [{"label": "Stop", "action": "end_task", "args": {"target": "task:t-1"}}]}
    return msg_cards.add(more.get("kind", "task"), more.get("section", "activity"), shaped, now=1000.0 + n,
                         folder=str(folder))


def test_a_card_has_the_contract_fields_and_an_m_id(tmp_path):
    made = card(tmp_path)
    assert re.fullmatch(r"m-[0-9a-f]{12}", made["id"])
    assert made == {"id": made["id"], "at": 1000.0, "kind": "task", "section": "activity", "headline": "Headline 0",
                    "detail": "Detail 0", "body": "Headline 0\nbody 0",
                    "buttons": [{"label": "Stop", "action": "end_task", "args": {"target": "task:t-1"}}]}


def test_get_finds_a_card_by_id_and_none_when_gone(tmp_path):
    made = card(tmp_path)
    assert msg_cards.get(made["id"], folder=str(tmp_path)) == made
    assert msg_cards.get("m-000000000000", folder=str(tmp_path)) is None
    assert msg_cards.get("", folder=str(tmp_path)) is None


def test_recent_is_newest_first_without_the_body(tmp_path):
    ids = [card(tmp_path, n)["id"] for n in range(5)]
    rows = msg_cards.recent(3, folder=str(tmp_path))
    assert [r["id"] for r in rows] == ids[::-1][:3]
    assert all("body" not in r for r in rows)
    assert set(rows[0]) == {"id", "at", "kind", "section", "headline", "detail", "buttons"}


def test_only_the_newest_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(msg_cards, "MAX_CARDS", 5)
    ids = [card(tmp_path, n)["id"] for n in range(23)]
    kept = [r["id"] for r in msg_cards.recent(100, folder=str(tmp_path))]
    assert kept[:5] == ids[::-1][:5]
    assert len(kept) <= 2 * 5, "the file is trimmed back once it holds twice the cap"
    assert msg_cards.get(ids[0], folder=str(tmp_path)) is None
    assert msg_cards.get(ids[-1], folder=str(tmp_path))["headline"] == "Headline 22"


def test_a_torn_line_is_skipped(tmp_path):
    made = card(tmp_path)
    with open(tmp_path / msg_cards.FILE, "a", encoding="utf-8") as handle:
        handle.write('{"id": "m-1234')
    assert [r["id"] for r in msg_cards.recent(folder=str(tmp_path))] == [made["id"]]
    later = card(tmp_path, 1)
    assert [r["id"] for r in msg_cards.recent(folder=str(tmp_path))] == [later["id"], made["id"]]


def test_no_file_is_no_cards(tmp_path):
    assert msg_cards.recent(folder=str(tmp_path)) == []
    assert msg_cards.get("m-abcdefabcdef", folder=str(tmp_path)) is None


def test_two_threads_never_lose_a_card(tmp_path, monkeypatch):
    monkeypatch.setattr(msg_cards, "MAX_CARDS", 1000)
    threads = [threading.Thread(target=lambda n=n: [card(tmp_path, n * 100 + i) for i in range(20)]) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(msg_cards.recent(1000, folder=str(tmp_path))) == 80


def test_the_store_lives_in_the_state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    made = msg_cards.add("task", "activity", {"headline": "h", "detail": "", "body": "h", "buttons": []}, now=1.0)
    line = (tmp_path / "state" / msg_cards.FILE).read_text(encoding="utf-8").strip()
    assert json.loads(line)["id"] == made["id"]
