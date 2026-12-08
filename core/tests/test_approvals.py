import asyncio
import json
import os

from approvals import Gate


def test_approve_flow_and_log(tmp_path):
    frames = []

    async def notify(frame):
        frames.append(frame)

    async def go():
        gate = Gate(str(tmp_path), notify=notify)
        task = asyncio.ensure_future(gate.ask("send", "Email to sam@example.com", "Subject: Lunch", source="email"))
        await asyncio.sleep(0)
        ask_id = next(iter(gate.open_records()))
        assert gate.resolve("appr:" + ask_id, "approve")
        return await task

    out = asyncio.run(go())
    assert out["decision"] == "approve"
    assert frames[0]["role"] == "approval" and frames[-1]["role"] == "approval_result"
    rows = [json.loads(line) for line in open(os.path.join(tmp_path, "approvals.log"))]
    assert rows[0]["decision"] == "approve" and rows[0]["kind"] == "send"


def test_stop_denies_everything_open(tmp_path):
    gate = Gate(str(tmp_path))

    async def quick():
        t = asyncio.ensure_future(gate.ask("action", "Click Submit"))
        await asyncio.sleep(0)
        gate.deny_all(by="timeout")
        return await t
    assert asyncio.run(quick())["decision"] == "deny"


def test_anything_but_approve_denies(tmp_path):
    gate = Gate(str(tmp_path))

    async def go():
        t = asyncio.ensure_future(gate.ask("command", "rm -rf build"))
        await asyncio.sleep(0)
        gate.resolve(next(iter(gate.open_records())), "maybe")
        return await t
    assert asyncio.run(go())["decision"] == "deny"


def test_unknown_id():
    assert Gate("/nonexistent").resolve("nope", "approve") is False
