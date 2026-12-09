"""Hermes' clarify requests become question cards; the person's answer goes back to Hermes."""
import asyncio
import json
import socket

import pytest

import questions as q

websockets = pytest.importorskip("websockets")
from websockets.asyncio.client import connect  # noqa: E402


def test_a_single_question_is_answered():
    async def go():
        qs = q.Questions()
        task = asyncio.ensure_future(q.answer_clarify(qs, {"session_id": "s", "question": "Which folder?",
                                                            "choices": ["Desktop", "Documents"]}))
        await asyncio.sleep(0)
        row = qs.rows()[0]
        assert row["text"] == "Which folder?" and row["options"] == ["Desktop", "Documents"]
        assert qs.answer("q:" + row["id"], "Documents")
        return await task
    assert asyncio.run(go()) == {"answer": "Documents"}


def test_a_batch_is_asked_one_by_one_and_returned_by_qid():
    async def go():
        qs = q.Questions()
        task = asyncio.ensure_future(q.answer_clarify(qs, {"session_id": "s", "questions": [
            {"qid": "a", "question": "Send it now?", "choices": ["Now", "Tonight"]},
            {"qid": "b", "question": "Anything to add?"}]}))
        answered = set()
        for text in ("Tonight", "Say thanks"):
            while not [r for r in qs.rows() if r["id"] not in answered]:
                await asyncio.sleep(0.01)
            row = [r for r in qs.rows() if r["id"] not in answered][0]
            answered.add(row["id"])
            qs.answer(row["id"], text)
        return await asyncio.wait_for(task, 5)
    assert asyncio.run(go()) == {"answers": {"a": "Tonight", "b": "Say thanks"}}


def test_nobody_answering_gives_hermes_nothing_never_a_guess():
    async def go():
        qs = q.Questions()
        return await qs.ask("Which folder?", timeout_s=0.01)
    assert asyncio.run(go()) is None


def test_an_empty_answer_or_unknown_question_is_refused():
    qs = q.Questions()
    assert qs.answer("nope", "x") is False


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_clarify_end_to_end_through_the_app_document(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "support"))
    monkeypatch.setenv("PA_HOME", str(tmp_path / "pa-home"))
    monkeypatch.setenv("PA_HERMES_HOME", str(tmp_path / "pa-home" / "hermes-home"))
    import server
    monkeypatch.setattr(server, "PORT", _free_port())

    async def go():
        c = server.Core()
        await c.listen()
        ws = await connect(f"ws://127.0.0.1:{server.PORT}")
        await ws.recv()
        await ws.send(json.dumps({"auth": c.token, "client": "desktop"}))
        await ws.recv()
        hermes = asyncio.ensure_future(c.on_hermes_request("clarify", {"session_id": "s", "question": "Which folder?"}))
        for _ in range(500):
            if c.questions.rows():
                break
            await asyncio.sleep(0.01)
        await ws.send(json.dumps({"cmd": "app_state", "window": "app"}))
        while True:
            f = json.loads(await asyncio.wait_for(ws.recv(), 5))
            if f.get("role") == "app_state":
                card = [n for n in f["data"]["strip"]["needs_you"] if n["kind"] == "question"][0]
                break
        assert card["title"] == "Which folder?" and card["options"] == []
        await ws.send(json.dumps({"cmd": "app_do", "id": "a1", "action": "answer", "target": card["id"],
                                  "answer": "the Projects folder"}))
        result = await asyncio.wait_for(hermes, 5)
        await ws.close()
        c._loopback.close()
        return result
    assert asyncio.run(go()) == {"answer": "the Projects folder"}
